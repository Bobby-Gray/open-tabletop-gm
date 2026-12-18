"""An autorun wait pushed aside by another GM loop says so and stops.

Each `autorun_wait.py` writes a fresh id to `.autorun-session`; a newer wait
overwrites it, and the older one notices and gives up. With two GM sessions on
one display, each restart knocks the other one out. The older wait used to
exit as if it had timed out, so its GM restarted it at once and the two took
turns stealing player messages without knowing why. A wait that is replaced
now prints `[autorun] superseded by another GM loop` and exits with its own
code, so the GM can stop instead of restarting (the rule is in SKILL.md).

The script keeps its runtime files next to itself, so each test runs a copy of
it as `__main__` from a scratch folder. The display URL is fixed at port 5001,
so the network (urlopen) and the push_stats.py child process are stubbed, and
`time.sleep` stands in for the passing of time: each tick is a moment where
another listener may act.
"""
from __future__ import annotations

import contextlib
import io
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
AUTORUN = REPO / "display" / "autorun_wait.py"
SUPERSEDED_LINE = "[autorun] superseded by another GM loop"


class _Run:
    def __init__(self, stdout: str, stderr: str, code: int, children: list) -> None:
        self.stdout, self.stderr, self.code, self.children = stdout, stderr, code, children


def _run_autorun(rt_dir: Path, on_tick=None) -> _Run:
    """Run one wait from `rt_dir`. `on_tick(n)` is called on each 0.3 s poll tick."""
    script = rt_dir / "autorun_wait.py"
    shutil.copy(AUTORUN, script)
    ticks = {"n": 0}

    def _sleep(_secs):
        ticks["n"] += 1
        if on_tick:
            on_tick(ticks["n"])

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch("subprocess.run") as child, \
            mock.patch("urllib.request.urlopen"), \
            mock.patch("time.sleep", side_effect=_sleep), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            runpy.run_path(str(script), run_name="__main__")
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    children = [list(c.args[0]) for c in child.call_args_list]
    return _Run(out.getvalue(), err.getvalue(), code, children)


class SupersededTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.rt = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _another_listener_starts(self, tick: int) -> None:
        if tick == 1:
            (self.rt / ".autorun-session").write_text("another-listener", encoding="utf-8")

    def test_a_replaced_wait_says_so_and_exits_with_its_own_code(self) -> None:
        run = _run_autorun(self.rt, self._another_listener_starts)
        self.assertIn(SUPERSEDED_LINE, run.stderr)
        self.assertEqual(run.stdout, "", "nothing on stdout: it is not a player action")
        self.assertNotIn(run.code, (0, 1), "needs an exit code of its own")

    def test_a_vanished_session_file_is_not_called_another_session(self) -> None:
        # A cleanup of the display folder also removes the file. Claiming a
        # second GM session then would make the only one stop; end like a
        # timeout instead.
        def tick(n: int) -> None:
            if n == 1:
                (self.rt / ".autorun-session").unlink()

        run = _run_autorun(self.rt, tick)
        self.assertNotIn(SUPERSEDED_LINE, run.stderr)
        self.assertEqual((run.stdout, run.code), ("", 0))

    def test_a_replaced_wait_leaves_the_waiting_indicator_to_the_new_one(self) -> None:
        run = _run_autorun(self.rt, self._another_listener_starts)
        hides = [c for c in run.children if "--autorun-waiting" in c and "false" in c]
        self.assertEqual(hides, [], "the newer wait is still waiting; its countdown must stay")

    def test_a_timeout_is_unchanged(self) -> None:
        run = _run_autorun(self.rt)
        self.assertEqual((run.stdout, run.code), ("", 0))
        self.assertNotIn(SUPERSEDED_LINE, run.stderr)
        self.assertIn("false", run.children[-1], "a timeout still hides the waiting indicator")

    def test_a_replaced_wait_leaves_the_players_action_to_the_new_one(self) -> None:
        def tick(n: int) -> None:
            if n == 1:
                (self.rt / ".autorun-session").write_text("another-listener", encoding="utf-8")
                (self.rt / ".input_queue").write_text("[Aldric]: I open the door.", encoding="utf-8")

        run = _run_autorun(self.rt, tick)
        self.assertEqual(run.stdout, "")
        self.assertIn(SUPERSEDED_LINE, run.stderr)
        self.assertEqual((self.rt / ".input_queue").read_text(encoding="utf-8"),
                         "[Aldric]: I open the door.")


class SupersededRuleDocTest(unittest.TestCase):
    """The GM's side: on the notice, stop instead of restarting the wait."""

    @classmethod
    def setUpClass(cls) -> None:
        skill = (REPO / "SKILL.md").read_text(encoding="utf-8")
        start = skill.index("**Autorun mode**")
        cls.autorun = skill[start: skill.index("Do NOT run the autorun wait", start)]
        cls.rule = next((line for line in cls.autorun.splitlines() if SUPERSEDED_LINE in line), "")

    def test_the_notice_stops_the_loop(self) -> None:
        self.assertIn("don't restart it", self.rule)
        self.assertIn("another GM session has this display", self.rule)

    def test_a_stopped_session_leaves_the_queue_alone(self) -> None:
        # check_input.py drains the same queue the other session's wait reads.
        self.assertIn("don't run `check_input.py`", self.rule)

    def test_the_stop_lasts_until_the_other_session_stops(self) -> None:
        self.assertIn("until the other session has stopped", self.rule)

    def test_only_the_newest_wait_counts(self) -> None:
        # Every wait claims the display when it starts, so an older wait of the
        # GM's own prints the same line when the GM's next wait replaces it.
        self.assertIn("the wait you started most recently", self.rule)

    def test_the_notice_is_read_before_the_timeout_restart(self) -> None:
        # Both leave AUTORUN empty; the restart rule must not swallow the notice.
        self.assertLess(self.autorun.index(SUPERSEDED_LINE),
                        self.autorun.index("silently restart the wait"))


if __name__ == "__main__":
    unittest.main()
