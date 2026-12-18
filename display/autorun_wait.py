#!/usr/bin/env python3
"""Pure-python autorun wait — TCC-safe replacement for autorun-wait.sh.

macOS TCC blocks shell-level file creation under ~/Documents, but python file
writes are permitted. autorun-wait.sh fails on its `echo > .autorun-wait.pid`
redirect when the OTGM repo lives there; this script does the identical job
(session-invalidation, countdown broadcast, input-queue poll, /queue/consumed
POST) using python I/O only.

Prints the queued player action(s) to stdout, or nothing on timeout (9 min).
A wait replaced by a newer one (another GM loop on the same display) prints
`[autorun] superseded by another GM loop` to stderr and exits 3.

Usage (from SKILL.md autorun bash block):
    AUTORUN=$(python3 <skill-base>/display/autorun_wait.py)
"""
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
import urllib.request

DISPLAY_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(DISPLAY_DIR, "..", "scripts"))
PUSH = os.path.join(DISPLAY_DIR, "push_stats.py")

try:
    from paths import find_campaign
except Exception:
    find_campaign = None

QFILE = os.path.join(DISPLAY_DIR, ".input_queue")
SESSION_FILE = os.path.join(DISPLAY_DIR, ".autorun-session")
CAMP_FILE = os.path.join(DISPLAY_DIR, ".campaign")
TOKEN_FILE = os.path.join(DISPLAY_DIR, ".token")
SCHEME_FILE = os.path.join(DISPLAY_DIR, ".scheme")

# Invalidate any previous wait loop by writing a new session id (python write — TCC-ok)
my_session = secrets.token_hex(8)
with open(SESSION_FILE, "w", encoding="utf-8") as f:
    f.write(my_session)

# Resolve autorun interval from the active campaign's state.md (default 60s)
interval = 60
if find_campaign is not None:
    try:
        import re
        camp = open(CAMP_FILE, encoding="utf-8").read().strip()
        txt = (find_campaign(camp) / "state.md").read_text(errors="replace", encoding="utf-8")
        m = re.search(r"autorun_interval:\s*(\d+)", txt)
        if m:
            interval = int(m.group(1))
    except Exception:
        pass

subprocess.run(
    [sys.executable, PUSH, "--autorun-waiting", "true", "--autorun-cycle", str(interval)],
    capture_output=True,
)


def _print_entries(entries):
    out = []
    for entry in entries:
        char = entry.get("character", "Player")
        text = (entry.get("text") or "").strip()
        if text:
            out.append(f"[{char}]: {text}")
    return "\n".join(out)


# Poll loop — exit when queue appears, session changes, or 9 minutes pass
content = ""
superseded = False
for _ in range(1800):  # 0.3s * 1800 = 9 min
    # Ownership first: a wait that has been replaced must leave the player's
    # action to the newer one instead of taking it.
    try:
        if open(SESSION_FILE, encoding="utf-8").read().strip() != my_session:
            superseded = True
            break
    except Exception:
        break
    if os.path.exists(QFILE):
        try:
            raw = open(QFILE, encoding="utf-8").read()
            os.unlink(QFILE)
        except Exception:
            raw = ""
        if raw:
            try:
                entries = json.loads(raw)
                content = _print_entries(entries) if isinstance(entries, list) else raw
            except Exception:
                content = raw
        break
    time.sleep(0.3)

if superseded:
    # The session file, the waiting indicator and the queue now belong to the
    # newer wait: touch none of them. stderr, so a loop that captures stdout
    # never mistakes the notice for a player action.
    sys.stderr.write("[autorun] superseded by another GM loop\n")
    sys.exit(3)

# Clean up our session file if it's still ours
try:
    if open(SESSION_FILE, encoding="utf-8").read().strip() == my_session:
        os.unlink(SESSION_FILE)
except Exception:
    pass

subprocess.run([sys.executable, PUSH, "--autorun-waiting", "false"], capture_output=True)

# Clear the display queue indicator on success
if content:
    try:
        scheme = open(SCHEME_FILE, encoding="utf-8").read().strip() if os.path.exists(SCHEME_FILE) else "http"
        token = open(TOKEN_FILE, encoding="utf-8").read().strip() if os.path.exists(TOKEN_FILE) else ""
        ctx = None
        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(
            f"{scheme}://localhost:5001/queue/consumed",
            data=b"", method="POST",
            headers={"X-DND-Token": token},
        )
        urllib.request.urlopen(req, timeout=1, context=ctx)
    except Exception:
        pass

if content:
    # Phrases the GM's last replies repeated, quoted back before the move that
    # starts the next turn (display/narration_loop.py).
    try:
        sys.path.insert(0, DISPLAY_DIR)
        from narration_loop import directive as _loop_directive
        _loop = _loop_directive()
        if _loop:
            content = _loop + "\n" + content
    except Exception:
        pass   # never let the check cost the turn its input

sys.stdout.write(content)
