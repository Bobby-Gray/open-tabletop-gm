"""A copy of the skill's scripts/ whose display/ holds stand-ins, not the display.

calendar.py and tracker.py find display/send.py and display/push_stats.py next
to their own folder. A test that runs the real scripts would post into
whatever display is running on this machine. `isolated_skill()` copies
scripts/ into a scratch skill folder and writes stand-ins for the two display
scripts: they log their arguments and stdin to display/calls.jsonl and never
open a socket.
"""
from __future__ import annotations

import json
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent

STUB = """\
import json, os, sys, time
body = sys.stdin.buffer.read().decode("utf-8") if {read_stdin} else ""
log = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls.jsonl")
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"script": os.path.basename(__file__),
                         "argv": sys.argv[1:], "stdin": body}}) + "\\n")
time.sleep({sleep})
sys.exit({exit_code})
"""


def write_stubs(display: pathlib.Path, sleep: float = 0, exit_code: int = 0) -> None:
    for name, read_stdin in (("send.py", True), ("push_stats.py", False)):
        (display / name).write_text(
            STUB.format(read_stdin=read_stdin, sleep=sleep, exit_code=exit_code),
            encoding="utf-8")


def isolated_skill(base: pathlib.Path) -> pathlib.Path:
    """Copy scripts/ under `base`/skill with stand-in display scripts.
    Returns the copied scripts/ folder."""
    skill = base / "skill"
    shutil.copytree(ROOT / "scripts", skill / "scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    display = skill / "display"
    display.mkdir(parents=True)
    write_stubs(display)
    return skill / "scripts"


def calls(scripts: pathlib.Path, script: str) -> list[tuple[list, str]]:
    """What the stand-in `script` was given, in order: (argv, stdin) per call."""
    log = scripts.parent / "display" / "calls.jsonl"
    if not log.exists():
        return []
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return [(r["argv"], r["stdin"]) for r in rows if r["script"] == script]
