"""A roll made on a phone reaches the GM's turn loop, once.

The phone's dice pad posts to /player-input/dice. The roll showed on the
display, but the GM's loop (autorun_wait.py, the PTY wrapper) reads only
`.input_queue`, so an unprompted roll never reached the GM. Now it reaches it
as `[<Character>] (roll): <text>`, and the queue is appended to, so lines that
land before the GM drains it are all kept: staged moves used to overwrite
whatever was already queued.

A roll that answers a pending `--dice-request` is not queued: the GM is
already blocked in `send.py --dice-request --wait` for it, and a queued copy
would reach the GM a second time on the next turn. A roll's label reaches the
GM, so it is cleaned exactly like a typed action's text.

The app runs in-process with its queue and trigger files pointed at a scratch
folder and its feed and log writes stubbed, so nothing here reaches a real
campaign or a running display.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import runpy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
DISPLAY = REPO / "display"
PARTY = {"players": [{"name": "Aldric"}, {"name": "Mira"}]}


def _load_app(rt: Path):
    if str(DISPLAY) not in sys.path:
        sys.path.insert(0, str(DISPLAY))
    spec = importlib.util.spec_from_file_location(f"_rolls_queue_app_{id(rt)}",
                                                  DISPLAY / "gm-display-app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.QUEUE_FILE = str(rt / ".input_queue")
    mod.TRIGGER_FILE = str(rt / ".input_trigger")
    mod._token_ok = lambda: True
    mod._device_ok = lambda device_id, ip: "approved"
    mod._persist_log = lambda *a, **k: None
    mod._persist_tail = lambda *a, **k: None
    mod._broadcast = lambda *a, **k: None
    mod._current_stats = dict(PARTY)
    return mod


class RollsQueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.rt = Path(self._tmp.name)
        self.app = _load_app(self.rt)
        self.client = self.app.app.test_client()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def roll(self, **body):
        body = {"character": "Aldric", "spec": "1d20", "modifier": 3, **body}
        r = self.client.post("/player-input/dice", json=body)
        self.assertEqual(r.status_code, 200, r.data)
        return r.get_json()

    def queued(self) -> list[str]:
        q = self.rt / ".input_queue"
        return q.read_text(encoding="utf-8").splitlines() if q.exists() else []

    def test_an_unprompted_roll_reaches_the_queue(self) -> None:
        res = self.roll(label="Perception")
        self.assertEqual(self.queued(), [f"[Aldric] (roll): {res['text']}"])

    def test_the_name_is_the_partys_spelling(self) -> None:
        self.roll(character="aldric")
        self.assertTrue(self.queued()[0].startswith("[Aldric] (roll): Aldric rolls"), self.queued())

    def test_a_roll_answering_a_request_is_not_queued(self) -> None:
        self.app._dice_pending["r1"] = {"chars": {"Aldric"}}
        self.roll(request_id="r1")
        self.assertEqual(self.queued(), [], "the request's --wait already hands it over")

    def test_no_roll_is_queued_for_a_stranger_everybody_or_before_the_party(self) -> None:
        self.roll(character="Grukk")
        self.roll(character="Everybody")
        self.app._current_stats = {}
        self.roll(character="Aldric")
        self.assertEqual(self.queued(), [])

    def test_an_unapproved_device_is_not_queued(self) -> None:
        self.app._device_ok = lambda device_id, ip: "pending"
        self.roll()
        self.assertEqual(self.queued(), [])

    def test_the_label_is_cleaned_like_an_action(self) -> None:
        res = self.roll(label="Stealth (DEX); rm -rf $HOME")
        self.assertNotIn("(DEX)", res["text"])
        self.assertNotIn(";", res["text"])
        self.assertNotIn("$", res["text"])
        self.assertIn("Stealth DEX", res["text"])

    def test_rolls_have_a_limit_of_their_own(self) -> None:
        for _ in range(self.app._ROLL_RATE_MAX + 3):
            self.roll()
        self.assertEqual(len(self.queued()), self.app._ROLL_RATE_MAX)
        # The moves' limit is untouched, so rolling never refuses a move.
        self.assertTrue(self.app._rate_ok("127.0.0.1"))

    def test_staged_moves_append_to_what_is_queued(self) -> None:
        # The bug: _check_auto_trigger wrote .input_queue with "w", so moves
        # fired after a roll wiped the roll out.
        self.roll()
        with self.app._staged_lock:
            self.app._staged["Aldric"] = {"text": "I open the door.", "ready": True, "timestamp": 0}
        self.app._expected_count = 1
        self.app._check_auto_trigger()
        lines = self.queued()
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].startswith("[Aldric] (roll): "))
        self.assertEqual(lines[1], "[Aldric]: I open the door.")

    def test_submit_now_moves_every_queued_line(self) -> None:
        self.roll()
        self.roll(character="Mira")
        self.assertEqual(self.client.post("/player-input/submit-now").status_code, 204)
        moved = (self.rt / ".input_trigger").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(moved), 2, moved)
        self.assertFalse((self.rt / ".input_queue").exists())

    def test_the_autorun_wait_hands_the_roll_to_the_gm(self) -> None:
        res = self.roll(label="Perception")
        script = self.rt / "autorun_wait.py"
        shutil.copy(DISPLAY / "autorun_wait.py", script)
        out = io.StringIO()
        with mock.patch("subprocess.run"), mock.patch("urllib.request.urlopen"), \
                mock.patch("time.sleep"), contextlib.redirect_stdout(out):
            try:
                runpy.run_path(str(script), run_name="__main__")
            except SystemExit:
                pass
        self.assertIn(f"[Aldric] (roll): {res['text']}", out.getvalue())


@unittest.skipIf(sys.platform == "win32", "the PTY wrapper is POSIX-only")
class WrapperRollLinesTest(unittest.TestCase):
    """The PTY wrapper injects the queue on Enter. It rejected any line not
    shaped `[Name]: text`, so a roll line would have dropped the whole queue,
    and a queue that grew past its caps by appending was dropped too."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        rt = Path(self._tmp.name)
        (rt / ".campaign").write_text("camp", encoding="utf-8")
        (rt / "stats.json").write_text('{"players": [{"name": "Aldric"}, {"name": "Mira"}]}',
                                       encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_rolls_wrapper", DISPLAY / "wrapper.py")
        self.w = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.w)
        self.w.CAMP_FILE = str(rt / ".campaign")
        self.w.STATS_FILE = str(rt / "stats.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_roll_line_is_injected_with_the_moves(self) -> None:
        raw = ("[Aldric] (roll): Aldric rolls 1d20+3: [14] +3 = 17 - Perception\n"
               "[Aldric]: I open the door.")
        # The text loses its brackets, as every injected line's text does.
        self.assertEqual(self.w._sanitize(raw),
                         "[Aldric] (roll): Aldric rolls 1d20+3: 14 +3 = 17 - Perception\n"
                         "[Aldric]: I open the door.")

    def test_a_roll_line_still_needs_a_party_name(self) -> None:
        self.assertIsNone(self.w._sanitize("[Grukk] (roll): Grukk rolls 1d20: [3] = 3"))

    def test_past_the_caps_the_newest_lines_are_kept(self) -> None:
        moves = [f"[Mira]: move {i}" for i in range(self.w._MAX_LINES + 2)]
        out = self.w._sanitize("\n".join(moves))
        self.assertIsNotNone(out, "an appended queue past the cap was dropped whole")
        self.assertEqual(out.splitlines(), moves[-self.w._MAX_LINES:])


if __name__ == "__main__":
    unittest.main()
