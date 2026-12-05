"""Tests for prefix-approvable scripts/gm_display_turn.py CLI."""

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TURN = ROOT / "scripts" / "gm_display_turn.py"


def _load_turn_module():
    spec = importlib.util.spec_from_file_location("gm_display_turn_under_test", TURN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GmDisplayTurnTests(unittest.TestCase):
    def _env(self, tmp: str) -> tuple[dict[str, str], pathlib.Path]:
        root = pathlib.Path(tmp)
        camp_root = root / "campaigns_root"
        rt_dir = root / "runtime"
        camp_root.mkdir(parents=True, exist_ok=True)
        rt_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["AGY_GM_CAMPAIGN_ROOT"] = str(camp_root)
        env["AGY_GM_RUNTIME_DIR"] = str(rt_dir)
        return env, rt_dir

    def test_poll_drains_staged_queue_as_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, rt_dir = self._env(tmp)
            (rt_dir / ".input_queue").write_text(
                json.dumps([{"character": "Aldric", "text": "Open the oak door."}]),
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(TURN), "poll", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertTrue(data["has_input"])
            self.assertIn("[Aldric]: Open the oak door.", data["lines"])
            self.assertFalse((rt_dir / ".input_queue").exists())

    def test_send_batch_file_orders_blocks_and_stats_cleanly(self):
        mod = _load_turn_module()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            log_file = tmp_path / "calls.jsonl"
            recorder = tmp_path / "recorder.py"
            recorder.write_text(
                "import json, pathlib, sys\n"
                f"log = pathlib.Path({str(log_file)!r})\n"
                "entry = {'argv': sys.argv[1:], 'stdin': sys.stdin.read()}\n"
                "with log.open('a', encoding='utf-8') as fh:\n"
                "    fh.write(json.dumps(entry) + '\\n')\n",
                encoding="utf-8",
            )

            batch = tmp_path / "batch.json"
            batch.write_text(
                json.dumps({
                    "player": {"name": "Aldric", "text": "Draw steel."},
                    "dice": "d20+5 = 18",
                    "narration": "Rain sheets down on the parapet.",
                    "stat_hp": ["Aldric:22:28"],
                    "npc": {"name": "Voss", "text": "Stand down!"},
                    "tutor": "Perception could reveal the archer on the roof.",
                    "turn_current": "Voss",
                }),
                encoding="utf-8",
            )

            orig_send, orig_push = mod.SEND_PY, mod.PUSH_PY
            mod.SEND_PY = recorder
            mod.PUSH_PY = recorder
            try:
                rc = mod.main(["send", "--batch-file", str(batch)])
                rc_alias = mod.main(["send", "--dice", "2d6+3 = 11"])
            finally:
                mod.SEND_PY = orig_send
                mod.PUSH_PY = orig_push

            self.assertEqual(rc, 0)
            self.assertEqual(rc_alias, 0)
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(calls), 7)
            self.assertEqual(calls[0]["argv"], ["--player", "Aldric"])
            self.assertEqual(calls[0]["stdin"], "Draw steel.")
            self.assertEqual(calls[1]["argv"], ["--dice"])
            self.assertEqual(calls[1]["stdin"], "d20+5 = 18")
            self.assertEqual(calls[2]["argv"], ["--stat-hp", "Aldric:22:28"])
            self.assertEqual(calls[2]["stdin"], "Rain sheets down on the parapet.")
            self.assertEqual(calls[3]["argv"], ["--npc", "Voss"])
            self.assertEqual(calls[3]["stdin"], "Stand down!")
            self.assertEqual(calls[4]["argv"], ["--tutor"])
            self.assertEqual(calls[5]["argv"], ["--turn-current", "Voss"])
            self.assertEqual(calls[6]["argv"], ["--dice"])
            self.assertEqual(calls[6]["stdin"], "2d6+3 = 11")

    def test_send_offline_silent_zero_and_hard_error_propagates(self):
        mod = _load_turn_module()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            offline_script = tmp_path / "offline.py"
            offline_script.write_text(
                "import sys\nsys.stderr.write('send.py: display offline — send dropped silently\\n')\nraise SystemExit(0)\n",
                encoding="utf-8",
            )
            fail_script = tmp_path / "fail.py"
            fail_script.write_text("raise SystemExit(3)\n", encoding="utf-8")

            orig_send, orig_push = mod.SEND_PY, mod.PUSH_PY
            try:
                mod.SEND_PY = offline_script
                mod.PUSH_PY = offline_script
                self.assertEqual(mod.main(["send", "--narration", "Fog rolls in."]), 0)

                mod.SEND_PY = fail_script
                self.assertEqual(mod.main(["send", "--narration", "Fog rolls in."]), 3)
            finally:
                mod.SEND_PY = orig_send
                mod.PUSH_PY = orig_push

    def test_send_invalid_pair_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, _ = self._env(tmp)
            res = subprocess.run(
                [sys.executable, str(TURN), "send", "--npc", "missing-colon"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("expects 'NAME:TEXT'", res.stderr)


if __name__ == "__main__":
    unittest.main()
