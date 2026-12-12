"""System scripts print their non-ASCII output on any console.

WHY
===
`systems/dnd5e/character.py levelup` crashed with UnicodeEncodeError on
Windows (cp1252) and under a non-UTF-8 locale: its output carries arrows and
dashes, and nothing forced the output streams to UTF-8. scripts/paths.py does
that for the scripts that import it, but the system scripts do not import it,
so `xp.py`, `ability-scores.py` and the rest had the same failure waiting.

Two checks, since neither is enough alone: the player-facing CLIs are run with
an ASCII output encoding forced, and every system script that prints a
non-ASCII literal is required to reconfigure its streams.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DND5E = ROOT / "systems" / "dnd5e"
NON_ASCII_PRINT = re.compile(r"print\([^\n]*[^\x00-\x7f]")


def _run_ascii(script: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0", "LC_ALL": "C"}
    return subprocess.run([sys.executable, str(DND5E / script), *args],
                          capture_output=True, env=env, timeout=60)


class AsciiConsoleTests(unittest.TestCase):
    def test_player_facing_clis_do_not_crash(self):
        for cmd in (
            ("character.py", "levelup", "--class", "fighter", "--from", "4",
             "--hp-roll", "6", "--con-mod", "2", "--hp", "0", "--max-hp", "36"),
            ("ability-scores.py", "roll"),
            ("xp.py", "-h"),
        ):
            with self.subTest(cmd=" ".join(cmd)):
                r = _run_ascii(*cmd)
                self.assertNotIn(b"UnicodeEncodeError", r.stderr, r.stderr.decode("utf-8", "replace"))
                self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def test_usage_text_prints(self):
        # No arguments prints the usage (with a dash) and exits 1 by design.
        r = _run_ascii("ability-scores.py")
        self.assertNotIn(b"UnicodeEncodeError", r.stderr)
        self.assertIn("—".encode("utf-8"), r.stdout)


class ReconfigureGuardTests(unittest.TestCase):
    def test_every_system_script_printing_non_ascii_reconfigures(self):
        offenders = []
        for p in sorted((ROOT / "systems").glob("*/*.py")):
            text = p.read_text(encoding="utf-8")
            if NON_ASCII_PRINT.search(text) and ".reconfigure(encoding=\"utf-8\")" not in text:
                offenders.append(str(p.relative_to(ROOT)))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
