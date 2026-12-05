#!/usr/bin/env python3
"""
gm_display_turn.py — Prefix-approvable single-invocation display CLI for Antigravity.

Replaces multi-line `$VAR` / `$(...)` / heredoc shell chains with direct Python
subcommands so Antigravity's prefix approval (`python3 .../scripts/gm_display_turn.py`)
matches every call cleanly.

Subcommands:
    poll [--wait] [--timeout SECONDS] [--json]
        Drain queued display player input (`display/check_input.py`), optionally
        blocking via `display/autorun_wait.py` when `--wait` is passed.

    send [--batch-file FILE] [--player NAME:TEXT] [--dice TEXT | --dice-text TEXT]
         [--narration TEXT | --narration-file FILE] [--npc NAME:TEXT ...]
         [--tutor TEXT] [--xp-award JSON] [--stat-* ...] [--turn-* ...]
        Deliver an ordered turn burst (player -> dice -> narration+stats -> npc
        -> tutor -> xp-award -> turn-order/current/round/clear) via
        `display/send.py` and `display/push_stats.py`. Exits 0 silently if display
        is offline.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sqlite3
import sys

PLUGIN_ROOT = pathlib.Path(os.path.abspath(__file__)).parent.parent
DISPLAY_DIR = PLUGIN_ROOT / "display"
SEND_PY = DISPLAY_DIR / "send.py"
PUSH_PY = DISPLAY_DIR / "push_stats.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(DISPLAY_DIR))
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))


def _child_env():
    from paths import child_env
    return child_env()


def _run_py(script: pathlib.Path, args: list[str], stdin_text: str = "", timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_child_env(),
        timeout=timeout,
        check=False,
    )


def _split_pair(raw: str, flag_name: str) -> tuple[str, str]:
    if ":" not in raw:
        raise ValueError(f"{flag_name} expects 'NAME:TEXT', got: {raw!r}")
    name, body = raw.split(":", 1)
    name = name.strip()
    if not name:
        raise ValueError(f"{flag_name} missing speaker name in: {raw!r}")
    return name, body.lstrip()


def cmd_poll(args: argparse.Namespace) -> int:
    from check_input import poll
    return poll(as_json=args.json, consumer=args.consumer, wait=args.wait, timeout=args.timeout)


def cmd_ack(args):
    from input_batches import acknowledge, release
    from check_input import notify
    action = release if args.cmd == "release" else acknowledge
    if not action(args.batch_id, args.consumer):
        raise ValueError("Batch belongs to another consumer or does not exist")
    notify()
    return 0


def cmd_register(args):
    from runtime_paths import alive, instance, local_request, rt
    data = instance()
    if not alive(data):
        raise ValueError("Display is offline")
    token_file = pathlib.Path(rt(".token"))
    token = token_file.read_text(encoding="utf-8").strip() if token_file.exists() else ""
    local_request(data, "/chunk", payload=json.dumps({"campaign": args.campaign}).encode(),
                  headers={"X-DND-Token": token})
    return 0


def cmd_lifecycle(args):
    flags = [name for name in ("--lan", "--tls") if getattr(args, name[2:], False)]
    proc = _run_py(PLUGIN_ROOT / "scripts" / "gm.py", ["display/lifecycle.py", args.cmd, *flags])
    return _forward_result(proc)


def _collect_stat_args(ns: argparse.Namespace, batch: dict) -> list[str]:
    cli: list[str] = []
    list_flags = (
        ("stat_hp", "--stat-hp"),
        ("stat_temp_hp", "--stat-temp-hp"),
        ("stat_slot_use", "--stat-slot-use"),
        ("stat_slot_restore", "--stat-slot-restore"),
        ("stat_condition_add", "--stat-condition-add"),
        ("stat_condition_remove", "--stat-condition-remove"),
        ("stat_concentrate", "--stat-concentrate"),
        ("stat_inventory_add", "--stat-inventory-add"),
        ("stat_inventory_remove", "--stat-inventory-remove"),
        ("effect_start", "--effect-start"),
        ("effect_end", "--effect-end"),
    )
    for attr, flag in list_flags:
        vals = list(getattr(ns, attr, None) or [])
        bvals = batch.get(attr) or []
        if isinstance(bvals, str):
            bvals = [bvals]
        for val in [*vals, *bvals]:
            cli.extend([flag, str(val)])

    scalar_flags = (
        ("set_campaign", "--set-campaign"),
        ("milestone_award", "--milestone-award"),
        ("milestone_spend", "--milestone-spend"),
        ("milestone_label", "--milestone-label"),
        ("milestone_reason", "--milestone-reason"),
    )
    for attr, flag in scalar_flags:
        val = getattr(ns, attr, None) or batch.get(attr)
        if val:
            cli.extend([flag, str(val)])
    return cli


def _forward_result(proc: subprocess.CompletedProcess) -> int:
    if proc.stdout:
        sys.stdout.write(proc.stdout)
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    return proc.returncode


def cmd_send(args: argparse.Namespace) -> int:
    batch: dict = {}
    if args.batch_file:
        batch_path = pathlib.Path(args.batch_file).expanduser()
        raw_batch = json.loads(batch_path.read_text(encoding="utf-8"))
        if not isinstance(raw_batch, dict):
            raise ValueError("--batch-file must decode to a JSON object")
        batch = raw_batch

    # 1. Player declaration(s)
    players: list[tuple[str, str]] = []
    if args.player_name and args.player_text:
        players.append((args.player_name, args.player_text))
    for item in args.player or []:
        players.append(_split_pair(item, "--player"))
    for item in batch.get("players", []):
        if isinstance(item, dict) and item.get("name") and item.get("text"):
            players.append((str(item["name"]), str(item["text"])))
    if isinstance(batch.get("player"), dict):
        p = batch["player"]
        if p.get("name") and p.get("text"):
            players.append((str(p["name"]), str(p["text"])))

    for name, text in players:
        if text.strip():
            rc = _forward_result(_run_py(SEND_PY, ["--player", name], stdin_text=text))
            if rc != 0:
                return rc

    # 2. Dice roll summary
    dice_text = args.dice_text or batch.get("dice") or ""
    if str(dice_text).strip():
        rc = _forward_result(_run_py(SEND_PY, ["--dice"], stdin_text=str(dice_text)))
        if rc != 0:
            return rc

    # 3. Narration + bundled stat flags
    narration = args.narration or ""
    if args.narration_file:
        narration = pathlib.Path(args.narration_file).expanduser().read_text(encoding="utf-8")
    if not narration and batch.get("narration"):
        narration = str(batch["narration"])

    stat_args = _collect_stat_args(args, batch)
    if narration.strip() or stat_args:
        rc = _forward_result(_run_py(SEND_PY, stat_args, stdin_text=narration))
        if rc != 0:
            return rc

    # 4. NPC dialogue
    npcs: list[tuple[str, str]] = [_split_pair(item, "--npc") for item in (args.npc or [])]
    for item in batch.get("npcs", []):
        if isinstance(item, dict) and item.get("name") and item.get("text"):
            npcs.append((str(item["name"]), str(item["text"])))
    if isinstance(batch.get("npc"), dict) and batch["npc"].get("name") and batch["npc"].get("text"):
        npcs.append((str(batch["npc"]["name"]), str(batch["npc"]["text"])))

    for name, text in npcs:
        if text.strip():
            rc = _forward_result(_run_py(SEND_PY, ["--npc", name], stdin_text=text))
            if rc != 0:
                return rc

    # 5. Tutor hint
    tutor = args.tutor or batch.get("tutor") or ""
    if str(tutor).strip():
        rc = _forward_result(_run_py(SEND_PY, ["--tutor"], stdin_text=str(tutor)))
        if rc != 0:
            return rc

    # 6. XP award banner (if supplied)
    xp_award = args.xp_award or batch.get("xp_award")
    if xp_award is not None:
        xp_json = json.dumps(xp_award) if isinstance(xp_award, dict) else str(xp_award)
        rc = _forward_result(_run_py(SEND_PY, ["--xp-award", xp_json]))
        if rc != 0:
            return rc

    # 7. Combat turn state via push_stats.py
    push_args: list[str] = []
    turn_order = args.turn_order or batch.get("turn_order")
    if turn_order is not None:
        push_args.extend([
            "--turn-order",
            json.dumps(turn_order) if not isinstance(turn_order, str) else turn_order,
        ])
    turn_current = args.turn_current or batch.get("turn_current")
    if turn_current:
        push_args.extend(["--turn-current", str(turn_current)])
    turn_round = args.turn_round if args.turn_round is not None else batch.get("turn_round")
    if turn_round is not None:
        push_args.extend(["--turn-round", str(turn_round)])
    if args.turn_clear or batch.get("turn_clear"):
        push_args.append("--turn-clear")

    if push_args:
        rc = _forward_result(_run_py(PUSH_PY, push_args))
        if rc != 0:
            return rc

    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gm_display_turn")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_poll = sub.add_parser("poll", help="Drain queued player actions (or wait with --wait)")
    sp_poll.add_argument("--wait", action="store_true", help="Wait via autorun_wait.py when queue is empty")
    sp_poll.add_argument("--timeout", type=int, default=0, help="Optional wait timeout in seconds")
    sp_poll.add_argument("--json", action="store_true", help="Print structured JSON result")
    sp_poll.add_argument("--consumer", help="Claim for this reader; acknowledge explicitly after delivery")
    sp_poll.set_defaults(func=cmd_poll)

    for name, help_text in (("ack", "Confirm a delivered batch"), ("release", "Release an undelivered claim")):
        reply = sub.add_parser(name, help=help_text)
        reply.add_argument("batch_id", type=int)
        reply.add_argument("--consumer", required=True)
        reply.set_defaults(func=cmd_ack)

    for name in ("start", "restart", "status", "stop"):
        action = sub.add_parser(name, help=f"{name.capitalize()} the workspace display")
        if name in ("start", "restart"):
            action.add_argument("--lan", action="store_true")
            action.add_argument("--tls", action="store_true")
        action.set_defaults(func=cmd_lifecycle)

    register = sub.add_parser("register", help="Restore this campaign's display log, tail and sidebar")
    register.add_argument("campaign")
    register.set_defaults(func=cmd_register)

    sp_send = sub.add_parser("send", help="Send ordered turn blocks + stat updates in one call")
    sp_send.add_argument("--batch-file", help="Path to UTF-8 JSON object describing turn payload")
    sp_send.add_argument("--player", action="append", metavar="NAME:TEXT", help="Send player action block")
    sp_send.add_argument("--player-name", help="Single player name paired with --player-text")
    sp_send.add_argument("--player-text", help="Single player text paired with --player-name")
    sp_send.add_argument("--dice", "--dice-text", dest="dice_text", help="Send dice result block")
    sp_send.add_argument("--narration", help="GM prose narration")
    sp_send.add_argument("--narration-file", help="Read GM prose narration from UTF-8 file")
    sp_send.add_argument("--npc", action="append", metavar="NAME:TEXT", help="Send NPC dialogue block")
    sp_send.add_argument("--tutor", help="Send tutor warning/hint block")
    sp_send.add_argument("--xp-award", help="Send XP award JSON payload")

    for flag in (
        "--stat-hp",
        "--stat-temp-hp",
        "--stat-slot-use",
        "--stat-slot-restore",
        "--stat-condition-add",
        "--stat-condition-remove",
        "--stat-concentrate",
        "--stat-inventory-add",
        "--stat-inventory-remove",
        "--effect-start",
        "--effect-end",
    ):
        sp_send.add_argument(flag, action="append")

    sp_send.add_argument("--set-campaign")
    sp_send.add_argument("--milestone-award")
    sp_send.add_argument("--milestone-spend")
    sp_send.add_argument("--milestone-label")
    sp_send.add_argument("--milestone-reason")

    sp_send.add_argument("--turn-order")
    sp_send.add_argument("--turn-current")
    sp_send.add_argument("--turn-round", type=int)
    sp_send.add_argument("--turn-clear", action="store_true")
    sp_send.set_defaults(func=cmd_send)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"gm_display_turn.py: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
