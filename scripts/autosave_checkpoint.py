#!/usr/bin/env python3
"""
autosave_checkpoint.py — Antigravity SessionStart & Stop continuity hook.

Designed for root `hooks.json`:
  - SessionStart (`--session-start`): inspects runtime `active-campaign.json`
    and, if valid, injects a lightweight startup note reminding the agent which
    campaign was previously active (waiting for the user's intent first).
  - Stop (default): fires at the end of a turn:
      1. Deterministic durability (every active turn with autosave enabled):
         copies `state.md` to `<runtime-dir>/<name>-<path digest>.autocheckpoint.md`.
      2. Cadence checkpoint (every Nth turn via `AGY_GM_AUTOSAVE_EVERY` or `10`):
         emits `{"decision": "continue", "reason": ...}` asking the GM to
         flush `## Live State Flags` + new graph edges before stopping.

Safe no-op when:
  - this conversation has no active game binding,
  - active campaign sets `autosave: off` in `state.md → ## Session Flags`,
  - `continuationActive` / `stop_hook_active` is truthy (prevents continuation loops),
  - `terminationReason` is present and not `"NO_TOOL_CALL"` (never force continuation
    after errors, cancellation, or max-invocation termination).

Manual usage:
  python3 scripts/autosave_checkpoint.py --campaign <name> [--snapshot-only]
  python3 scripts/autosave_checkpoint.py --status [--campaign <name>]
  python3 scripts/autosave_checkpoint.py --session-start
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import pathlib
import hashlib
import re
import tempfile
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths
from gm import file_lock

DEFAULT_EVERY_N = 10
ACTIVE_MARKER = "active-campaign.json"

CHECKPOINT_REASON = (
    "Continuity autosave checkpoint (turn cadence reached). Before yielding the "
    "turn, silently flush continuity anchors: update state.md → ## Live State Flags "
    "(cover, faction stances, NPC dispositions), record any new relationships via "
    "gm_graph.py if needed, and keep recent beats in session_tail. Do not narrate "
    "this checkpoint to the player and do not run a full /gm save."
)


def _read_stdin_json() -> dict:
    """Parse Antigravity hook JSON payload from stdin cleanly."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}
    if not raw.strip():
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError):
        return {}


def _safe(name: str) -> str:
    slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    return slug if slug == name else slug + "-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


def active_campaign() -> str | None:
    """Return active campaign name from `<runtime-dir>/active-campaign.json`."""
    marker = paths.runtime_dir(use_data_override=False) / ACTIVE_MARKER
    if not marker.exists():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = data.get("name")
    return name.strip() if isinstance(name, str) and name.strip() else None


def _section(text: str, header: str) -> str | None:
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip() == header:
            start = i + 1
            break
    if start is None:
        return None
    body = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def autosave_enabled(directory: pathlib.Path) -> bool:
    """Read `autosave` flag from `state.md → ## Session Flags` (default True)."""
    state = directory / "state.md"
    if not state.exists():
        return False
    try:
        text = state.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    flags = _section(text, "## Session Flags")
    if flags is None:
        return True
    values = re.findall(r"^\s*(?:[-*]\s+)?autosave\s*:\s*`?(on|off|true|false|enabled|disabled)`?\s*(?:#.*)?$", flags, re.I | re.M)
    return not values or values[-1].lower() in ("on", "true", "enabled")


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def _workspace():
    project = paths.project_context()
    workspace = project["project_root"] if project else os.environ.get("AGY_GM_WORKSPACE") or os.getcwd()
    return paths.path_text(pathlib.Path(workspace).resolve())


def _binding(session):
    if not session or not isinstance(session, str):
        return None
    key = hashlib.sha256((_workspace() + "\0" + paths.path_text(session)).encode("utf-8", "surrogateescape")).hexdigest()
    return paths.runtime_dir(use_data_override=False) / "sessions" / (key + ".json")


def _read_binding(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def decide(stdin_obj: dict, prev_turns: int, every_n: int = DEFAULT_EVERY_N) -> tuple[int, str | None]:
    """Pure Stop-hook cadence logic.

    Supports both Antigravity (`continuationActive`, `terminationReason`) and
    generic test fields (`stop_hook_active`).
    """
    if stdin_obj.get("continuationActive") or stdin_obj.get("stop_hook_active"):
        return prev_turns, None

    term = stdin_obj.get("terminationReason")
    if term and term != "NO_TOOL_CALL":
        return prev_turns, None

    turns = prev_turns + 1
    if every_n > 0 and turns % every_n == 0:
        return 0, CHECKPOINT_REASON
    return turns, None


def snapshot(directory, runtime):
    # Different global campaign directories can share a name and a runtime.
    slug = _safe(paths.path_text(directory.name))
    digest = hashlib.sha256(os.fsencode(directory)).hexdigest()[:12]
    dest = runtime / paths.filesystem_name(f"{slug}-{digest}.autocheckpoint.md")
    _atomic(dest, (directory / "state.md").read_bytes())
    return dest


def _every_from_env() -> int:
    raw = (
        os.environ.get("AGY_GM_AUTOSAVE_EVERY", "").strip()
        or os.environ.get("GM_AUTOSAVE_EVERY", "").strip()
        or os.environ.get("DND_AUTOSAVE_EVERY", "").strip()
    )
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_EVERY_N


def _handle_session_start(campaign, session):
    if not session:
        print("{}")
        return 0
    msg = (f"Tabletop GM session ID: {json.dumps(session)}. Workspace: {json.dumps(_workspace())}. "
           "When the player starts or loads a game, pass this ID and workspace to autosave_checkpoint.py "
           "with --session-id and --workspace. Use the same pair on end or abandon.")
    if campaign:
        msg += f" Last played: {json.dumps(campaign)}. Wait for the player's /gm load before resuming."
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Antigravity GM continuity autosave hook.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--bind", metavar="CAMPAIGN", help="Bind this conversation to an existing campaign")
    action.add_argument("--unbind", action="store_true", help="End this conversation's active game")
    parser.add_argument("--workspace", help="Workspace path supplied by the SessionStart hook")
    parser.add_argument("--session-id", help="Conversation ID supplied by the SessionStart hook")
    parser.add_argument("--campaign", help="Override active campaign (manual/testing).")
    parser.add_argument(
        "--snapshot-only",
        action="store_true",
        help="Write recovery snapshot and exit without emitting a Stop continuation.",
    )
    parser.add_argument(
        "--session-start",
        action="store_true",
        help="Run SessionStart injection handler and exit.",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print active campaign and turn counter.",
    )
    parser.add_argument(
        "--every",
        type=int,
        default=None,
        help=f"Turns between micro-save prompts (default {DEFAULT_EVERY_N}).",
    )
    args = parser.parse_args(argv)

    stdin_obj = _read_stdin_json()
    paths.set_hook_workspace(stdin_obj)
    if args.workspace:
        os.environ["AGY_GM_WORKSPACE"] = paths.filesystem_name(args.workspace)
    sid = (args.session_id or stdin_obj.get("conversationId") or stdin_obj.get("session_id")
           or os.environ.get("AGY_CONVERSATION_ID"))
    binding = _binding(sid)
    if args.session_start or stdin_obj.get("hookEventName") == "SessionStart":
        return _handle_session_start(active_campaign(), sid)
    lock = file_lock(binding.with_suffix(".lock")) if binding and (args.bind or binding.exists()) else contextlib.nullcontext()
    with lock:
        return _handle_binding(args, parser, stdin_obj, binding)


def _handle_binding(args, parser, stdin_obj, binding):
    current = _read_binding(binding)
    if args.bind or args.unbind:
        if not binding:
            parser.error("--bind/--unbind requires the current conversation's --session-id")
        if args.unbind:
            binding.unlink(missing_ok=True)
            return 0
        try:
            camp_dir = paths.find_campaign(args.bind)
        except ValueError as exc:
            parser.error(str(exc))
        if not (camp_dir / "state.md").is_file():
            parser.error("Campaign has no state.md")
        directory = paths.path_text(camp_dir.resolve())
        campaign_name = paths.path_text(args.bind)
        if current.get("directory") != directory:
            info = {"name": campaign_name, "directory": directory, "runtime": paths.path_text(paths.runtime_dir().resolve()), "turns": 0}
            _atomic(binding, json.dumps(info).encode())
        _atomic(paths.runtime_dir(use_data_override=False) / ACTIVE_MARKER, json.dumps({"name": campaign_name}).encode())
        return 0
    campaign = args.campaign or current.get("name")
    if args.status:
        print(f"active_campaign: {campaign or '(none)'}")
        print(f"turns_since_checkpoint: {current.get('turns', 0)}")
        return 0
    every_n = args.every if args.every is not None else _every_from_env()
    prev = current.get("turns", 0)
    new_turns, reason = decide(stdin_obj, prev, every_n)
    if args.campaign:
        directory = paths.find_campaign(args.campaign).resolve()
        runtime = paths.runtime_dir()
    else:
        directory = pathlib.Path(paths.filesystem_name(current["directory"])) if current.get("directory") else None
        runtime = pathlib.Path(paths.filesystem_name(current["runtime"])) if current.get("runtime") else None
        ctx = paths.project_context()
        if ctx and directory and runtime:
            # Pre-upgrade bindings may refer to an external root that the project
            # can no longer use. A fresh bind selects the local campaign.
            try:
                root = paths.checked_project_data_root(ctx["project_root"], runtime.parent)
                expected = root / "campaigns" / paths.filesystem_name(paths.validate_name(campaign))
                if (directory.resolve() != expected.resolve()
                        or not (directory / "state.md").resolve().is_relative_to(root)
                        or runtime.resolve() != (root / ".runtime").resolve()):
                    raise ValueError("stale project binding")
            except (OSError, ValueError, TypeError):
                if not args.snapshot_only:
                    print(json.dumps({"decision": "stop"}))
                return 0
    if not directory or not runtime or not autosave_enabled(directory) or (new_turns == prev and not reason):
        if not args.snapshot_only:
            print(json.dumps({"decision": "stop"}))
        return 0
    snapshot(directory, runtime)
    if args.snapshot_only:
        return 0
    if binding and current.get("name") == campaign:
        _atomic(binding, json.dumps(dict(current, turns=new_turns)).encode())
    if reason:
        print(json.dumps({"decision": "continue", "reason": reason}))
    else:
        print(json.dumps({"decision": "stop"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
