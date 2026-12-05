"""
session_recap.py — deterministic state-diff between two character snapshots.

Re-implemented in plain Python + JSON + markdown character sheets (zero LLM).
Covers both D&D 5e sheets (HP, Temp HP, level, hit dice, death saves,
exhaustion, inspiration, concentration, conditions, spell slots) AND non-5e
system resource pools (Sanity, Magic Points, Luck, System Strain, Hero Points,
Focus Points, Resolve, Stress) when present on character sheets.

CLI:
  python3 session_recap.py snapshot --campaign NAME [--out FILE] [--print]
  python3 session_recap.py diff --campaign NAME [--before FILE] [--after FILE] [--json] [--no-roll]
  python3 session_recap.py diff-files A.json B.json [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import sqlite3
import uuid
from contextlib import closing
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from paths import find_campaign
except ImportError:  # pragma: no cover - allow standalone import
    find_campaign = None  # type: ignore


_SRD_CONDITIONS = {
    "blinded", "charmed", "deafened", "exhausted", "frightened", "grappled",
    "incapacitated", "invisible", "paralyzed", "petrified", "poisoned",
    "prone", "restrained", "stunned", "unconscious",
}

# Multi-system secondary pool headers (`**<Label>:** cur / max`) tracked alongside HP.
_RESOURCE_POOLS = (
    "Sanity",
    "Magic Points",
    "Luck",
    "System Strain",
    "Hero Points",
    "Focus Points",
    "Resolve",
    "Stress",
)


def _first(pattern: str, text: str, flags: int = re.IGNORECASE):
    m = re.search(pattern, text, flags)
    return m if m else None


def parse_character_sheet(text: str) -> dict:
    """Parse a character-sheet markdown file into a snapshot dict."""
    snap: dict = {
        "name": "",
        "level": None,
        "current_hp": None,
        "max_hp": None,
        "temp_hp": 0,
        "hit_dice_remaining": {},
        "death_saves": {"successes": 0, "failures": 0},
        "exhaustion": 0,
        "inspiration": False,
        "concentration": None,
        "conditions": [],
        "spell_slots_expended": {},
        "resources": {},
    }

    m = _first(r"^#\s+(.+?)\s*$", text, re.MULTILINE)
    if m:
        snap["name"] = m.group(1).strip().strip("<>")

    m = _first(r"\*\*Level:\*\*\s*([0-9]+)", text)
    if m:
        snap["level"] = int(m.group(1))

    m = _first(r"\*\*HP:\*\*\s*([0-9]+)\s*/\s*([0-9]+)", text)
    if m:
        snap["current_hp"] = int(m.group(1))
        snap["max_hp"] = int(m.group(2))

    m = _first(r"\*\*Temp HP:\*\*\s*([0-9]+)", text)
    if m:
        snap["temp_hp"] = int(m.group(1))

    m = _first(r"\*\*Hit Dice:\*\*\s*([0-9]+)d([0-9]+)\s*\(remaining:\s*([0-9]+)\)", text)
    if m:
        die = f"d{m.group(2)}"
        snap["hit_dice_remaining"][die] = int(m.group(3))

    m = _first(r"Successes:\s*([0-9]+)\s*\|\s*Failures:\s*([0-9]+)", text)
    if m:
        snap["death_saves"] = {
            "successes": int(m.group(1)),
            "failures": int(m.group(2)),
        }

    m = _first(r"\*\*Exhaustion:\*\*\s*([0-9]+)", text)
    if m:
        snap["exhaustion"] = int(m.group(1))

    m = _first(r"\*\*Inspiration:\*\*\s*(yes|no|true|false|1|0|✓|—)", text)
    if m:
        snap["inspiration"] = m.group(1).lower() in {"yes", "true", "1", "✓"}

    m = _first(r"\*\*Conditions:\*\*\s*(.+)$", text, re.IGNORECASE | re.MULTILINE)
    if m:
        snap["conditions"] = _parse_conditions(m.group(1))

    m = _first(r"\*\*Concentration:\*\*\s*(.+)$", text, re.IGNORECASE | re.MULTILINE)
    if m:
        val = m.group(1).strip()
        if val and val.lower() not in {"none", "—", "-", "n/a"}:
            snap["concentration"] = val

    snap["spell_slots_expended"].update(_parse_spell_slots(text))

    # Multi-system pools (only recorded when explicitly present on the sheet).
    for pool in _RESOURCE_POOLS:
        pat = rf"\*\*{re.escape(pool)}:\*\*\s*([0-9]+)(?:\s*/\s*([0-9]+))?"
        pm = _first(pat, text)
        if pm:
            cur = int(pm.group(1))
            mx = int(pm.group(2)) if pm.group(2) is not None else None
            snap["resources"][pool] = {"current": cur, "max": mx}

    return snap


_LEVEL_TOKENS = {
    "1st": "1", "2nd": "2", "3rd": "3", "4th": "4", "5th": "5",
    "6th": "6", "7th": "7", "8th": "8", "9th": "9",
}


def _parse_spell_slots(text: str) -> dict:
    """Parse the Spell Slots table into {slot_level_str: used_count}."""
    out: dict = {}
    section = _first(r"##\s*Spell Slots.*?(?=\n##\s|\Z)", text, re.IGNORECASE | re.DOTALL)
    if not section:
        return out
    body = section.group(0)
    for row in re.finditer(r"^\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|",
                           body, re.MULTILINE):
        lvl_raw = row.group(1).strip().lower()
        if lvl_raw in {"level", "---", ""} or set(lvl_raw) <= {"-", " "}:
            continue
        used_raw = row.group(3).strip()
        lvl = _LEVEL_TOKENS.get(lvl_raw, lvl_raw.rstrip("stndrh"))
        try:
            used = int(used_raw)
        except ValueError:
            continue
        if used:
            out[lvl] = used
    return out


def _parse_conditions(raw: str) -> list:
    """Split a comma/space list of conditions and normalize to lowercase."""
    tokens = re.split(r"[,/]| and ", raw)
    out = []
    for tok in tokens:
        c = tok.strip().lower().strip(".")
        if not c or c in {"none", "—", "-", "n/a"}:
            continue
        out.append(c)
    return out


def _merge_tracker(snap: dict, tracker: dict) -> None:
    """Overlay live conditions/concentration/death saves from tracker.json."""
    if not snap.get("name"):
        return
    key = snap["name"].lower()
    entry = tracker.get(key)
    if not entry:
        return
    conds = entry.get("conditions")
    if conds:
        merged = set(snap.get("conditions") or []) | {c.lower() for c in conds}
        snap["conditions"] = sorted(merged)
    if "concentration" in entry:
        snap["concentration"] = entry["concentration"]
    if entry.get("exhaustion"):
        snap["exhaustion"] = max(snap.get("exhaustion") or 0, int(entry["exhaustion"]))
    ds = entry.get("death_saves")
    if ds:
        snap["death_saves"] = {
            "successes": ds.get("successes", 0),
            "failures": ds.get("failures", 0),
        }


def snapshot_party(campaign_dir: pathlib.Path) -> dict:
    """Build a full-party snapshot from <campaign>/characters/*.md + tracker.json."""
    chars: dict = {}
    char_dir = campaign_dir / "characters"
    if char_dir.is_dir():
        for sheet in sorted(char_dir.glob("*.md")):
            snap = parse_character_sheet(sheet.read_text(encoding="utf-8"))
            if not snap.get("name"):
                snap["name"] = sheet.stem
            chars[snap["name"]] = snap

    tracker_path = campaign_dir / "tracker.json"
    if tracker_path.exists():
        try:
            tracker = json.loads(tracker_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            tracker = {}
        for snap in chars.values():
            _merge_tracker(snap, tracker)

    return {"taken": int(time.time()), "characters": chars}


def diff_character(before: dict, after: dict) -> list:
    """Compute ordered list of change dicts between two character snapshots."""
    name = after.get("name") or before.get("name") or "?"
    out: list = []

    def add(kind, b, a, detail=""):
        out.append({"character": name, "kind": kind, "before": b,
                    "after": a, "detail": detail})

    if before.get("current_hp") != after.get("current_hp"):
        add("hp", before.get("current_hp"), after.get("current_hp"))
    if before.get("max_hp") != after.get("max_hp"):
        add("max_hp", before.get("max_hp"), after.get("max_hp"))
    if (before.get("temp_hp") or 0) != (after.get("temp_hp") or 0):
        add("temp_hp", before.get("temp_hp") or 0, after.get("temp_hp") or 0)
    if before.get("level") != after.get("level"):
        add("level", before.get("level"), after.get("level"))
    if (before.get("exhaustion") or 0) != (after.get("exhaustion") or 0):
        add("exhaustion", before.get("exhaustion") or 0,
            after.get("exhaustion") or 0)
    if bool(before.get("inspiration")) != bool(after.get("inspiration")):
        add("inspiration", bool(before.get("inspiration")),
            bool(after.get("inspiration")))
    if before.get("concentration") != after.get("concentration"):
        add("concentration", before.get("concentration"),
            after.get("concentration"))

    before_conds = set(before.get("conditions") or [])
    after_conds = set(after.get("conditions") or [])
    for c in sorted(after_conds - before_conds):
        add("condition_added", None, c)
    for c in sorted(before_conds - after_conds):
        add("condition_removed", c, None)

    bslots = before.get("spell_slots_expended") or {}
    aslots = after.get("spell_slots_expended") or {}
    for lvl in sorted(set(bslots) | set(aslots), key=lambda x: str(x)):
        b = bslots.get(lvl, 0)
        a = aslots.get(lvl, 0)
        if b != a:
            add("spell_slot", b, a, detail=f"level {lvl}")

    bhd = before.get("hit_dice_remaining") or {}
    ahd = after.get("hit_dice_remaining") or {}
    for die in sorted(set(bhd) | set(ahd)):
        b = bhd.get(die, 0)
        a = ahd.get(die, 0)
        if b != a:
            add("hit_die", b, a, detail=die)

    bds = before.get("death_saves") or {}
    ads = after.get("death_saves") or {}
    if bds.get("successes", 0) != ads.get("successes", 0):
        add("death_save_success", bds.get("successes", 0), ads.get("successes", 0))
    if bds.get("failures", 0) != ads.get("failures", 0):
        add("death_save_failure", bds.get("failures", 0), ads.get("failures", 0))

    bres = before.get("resources") or {}
    ares = after.get("resources") or {}
    for pool in sorted(set(bres) & set(ares)):
        bc = bres[pool].get("current")
        ac = ares[pool].get("current")
        if bc != ac:
            add("resource", bc, ac, detail=pool)

    return out


def diff_party(before: dict, after: dict) -> list:
    """Diff two party snapshots matched by character name."""
    bchars = before.get("characters", {})
    achars = after.get("characters", {})
    changes: list = []
    for name in sorted(bchars.keys() & achars.keys()):
        changes.extend(diff_character(bchars[name], achars[name]))
    return changes


def _phrase(c: dict) -> str:
    kind = c["kind"]
    b, a, detail = c["before"], c["after"], c.get("detail", "")
    if kind == "hp":
        if b is None or a is None:
            return f"HP now {a}"
        delta = int(a) - int(b)
        if delta < 0:
            return f"took {abs(delta)} damage ({b}→{a} HP)"
        if delta > 0:
            return f"healed {delta} HP ({b}→{a})"
    if kind == "max_hp":
        return f"max HP {b}→{a}"
    if kind == "temp_hp":
        return f"temp HP {b}→{a}"
    if kind == "level":
        return f"levelled up to {a}"
    if kind == "exhaustion":
        delta = int(a) - int(b)
        if delta > 0:
            return f"gained {delta} exhaustion (now {a})"
        return f"recovered exhaustion (now {a})"
    if kind == "inspiration":
        return "gained Inspiration" if a else "spent Inspiration"
    if kind == "concentration":
        if a:
            return f"concentrating on {a}"
        return f"dropped concentration on {b}"
    if kind == "condition_added":
        return f"gained {a.capitalize()}"
    if kind == "condition_removed":
        return f"no longer {b.capitalize()}"
    if kind == "spell_slot":
        delta = int(a) - int(b)
        if delta > 0:
            return f"spent {delta} {detail} slot{'s' if delta != 1 else ''}"
        return f"recovered {abs(delta)} {detail} slot{'s' if abs(delta) != 1 else ''}"
    if kind == "hit_die":
        delta = int(a) - int(b)
        if delta < 0:
            return f"spent {abs(delta)} {detail} hit die"
        return f"recovered {delta} {detail} hit die"
    if kind == "death_save_success":
        return f"death-save successes {b}→{a}"
    if kind == "death_save_failure":
        return f"death-save failures {b}→{a}"
    if kind == "resource":
        return f"{detail} {b}→{a}"
    return ""


def render_summary(changes: list) -> str:
    """One-paragraph plain-English summary grouped by character."""
    if not changes:
        return ""
    by_char: dict = {}
    for c in changes:
        by_char.setdefault(c["character"], []).append(c)
    lines = []
    for char, ch_list in by_char.items():
        phrases = [p for p in (_phrase(c) for c in ch_list) if p]
        if phrases:
            lines.append(f"{char}: {'; '.join(phrases)}.")
    return " ".join(lines)


def _resolve_campaign(name):
    folder = find_campaign(name)
    if not (folder / "state.md").is_file():
        raise ValueError(f"Campaign has no state.md: {name}")
    return folder


def _legacy(folder, name):
    path = folder / ".recap" / (name + ".json")
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def cmd_record(args):
    folder = _resolve_campaign(args.campaign)
    owner = args.session_id or os.environ.get("AGY_CONVERSATION_ID", "")
    if getattr(args, "new_session", False):
        owner = uuid.uuid4().hex
    rdir = folder / ".recap"
    if args.cmd == "discard" and not (rdir / "history.sqlite3").exists():
        return 0
    rdir.mkdir(exist_ok=True)
    with closing(sqlite3.connect(rdir / "history.sqlite3")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, start TEXT NOT NULL, end TEXT)")
        columns = {col[1] for col in db.execute("PRAGMA table_info(sessions)")}
        if "owner" not in columns:
            # Pre-conversation snapshots remain available to the original unscoped CLI.
            db.execute("ALTER TABLE sessions ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE sessions ADD COLUMN finished INTEGER")
            db.execute("UPDATE sessions SET finished=id WHERE end IS NOT NULL")
            db.execute("CREATE UNIQUE INDEX one_open_per_owner ON sessions(owner) WHERE end IS NULL")
        opened = db.execute("SELECT id FROM sessions WHERE owner=? AND end IS NULL", (owner,)).fetchone()
        if args.cmd == "discard":
            if opened:
                db.execute("DELETE FROM sessions WHERE id=?", opened)
            return 0
        now = snapshot_party(folder)
        data = json.dumps(now)
        if args.cmd == "begin":
            if not opened:
                db.execute("INSERT INTO sessions(owner,start) VALUES (?,?)", (owner, data))
            if getattr(args, "new_session", False):
                print(owner)
            return 0
        finished = db.execute("SELECT COALESCE(MAX(finished),0)+1 FROM sessions").fetchone()[0]
        if opened:
            db.execute("UPDATE sessions SET end=?, finished=? WHERE id=?", (data, finished, opened[0]))
        elif args.cmd == "end" and owner:
            # A retry after end (or after discard) cannot borrow another game's opening.
            return 0
        else:
            # Older workflows only took a snapshot at /gm end. Use the last
            # completed party as their starting point and make retries idempotent.
            row = db.execute("SELECT end FROM sessions WHERE owner=? AND end IS NOT NULL "
                             "ORDER BY finished DESC LIMIT 1", (owner,)).fetchone()
            previous = json.loads(row[0]) if row else _legacy(folder, "last")
            if not row or previous["characters"] != now["characters"]:
                db.execute("INSERT INTO sessions(owner,start,end,finished) VALUES (?,?,?,?)",
                           (owner, json.dumps(previous or now), data, finished))
    if getattr(args, "out", None):
        pathlib.Path(args.out).expanduser().write_text(data, encoding="utf-8")
    if getattr(args, "print", False):
        print(data)
    return 0


def cmd_diff(args):
    folder = _resolve_campaign(args.campaign)
    if args.before or args.after:
        before = (json.loads(pathlib.Path(args.before).expanduser().read_text(encoding="utf-8"))
                  if args.before else _legacy(folder, "last"))
        after = (json.loads(pathlib.Path(args.after).expanduser().read_text(encoding="utf-8"))
                 if args.after else snapshot_party(folder))
    else:
        history = folder / ".recap" / "history.sqlite3"
        row = None
        owner = None if args.latest else args.session_id or os.environ.get("AGY_CONVERSATION_ID")
        if history.is_file():
            with closing(sqlite3.connect(history.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                columns = {col[1] for col in db.execute("PRAGMA table_info(sessions)")}
                if "owner" in columns:
                    row = db.execute("SELECT start,end FROM sessions WHERE end IS NOT NULL "
                                     "AND (? IS NULL OR owner=?) ORDER BY finished DESC LIMIT 1",
                                     (owner, owner)).fetchone()
                elif columns and not owner:
                    row = db.execute("SELECT start,end FROM sessions WHERE end IS NOT NULL "
                                     "ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            before, after = map(json.loads, row)
        elif owner:
            before = after = None
        else:
            last = _legacy(folder, "last")
            previous = _legacy(folder, "prev")
            before = previous or last
            after = last if previous and last else snapshot_party(folder)
    changes = diff_party(before, after) if before and after else []
    summary = render_summary(changes)
    if args.json:
        print(json.dumps({"changes": changes, "summary": summary}, indent=2))
    else:
        print(summary or "# no recorded state changes")
    return 0


def cmd_diff_files(args) -> int:
    before = json.loads(pathlib.Path(args.before).expanduser().read_text(encoding="utf-8"))
    after = json.loads(pathlib.Path(args.after).expanduser().read_text(encoding="utf-8"))
    changes = diff_party(before, after)
    summary = render_summary(changes)
    if args.json:
        print(json.dumps({"changes": changes, "summary": summary}, indent=2, ensure_ascii=False))
    else:
        print(summary if summary else "# no state changes")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="session_recap", description=__doc__.split("\n", 2)[1])
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("snapshot", help="snapshot the party's current state")
    sp.add_argument("--campaign", required=True)
    sp.add_argument("--session-id", help="AGY conversation ID")
    sp.add_argument("--out", help="also write the snapshot JSON to this path")
    sp.add_argument("--print", action="store_true", help="print snapshot to stdout")
    sp.set_defaults(func=cmd_record)
    for name in ("begin", "end", "discard"):
        action = sub.add_parser(name, help=f"{name} the current session snapshot")
        action.add_argument("--campaign", required=True)
        identity = action.add_mutually_exclusive_group()
        identity.add_argument("--session-id", help="AGY conversation ID (default: AGY_CONVERSATION_ID)")
        if name == "begin":
            identity.add_argument("--new-session", action="store_true", help="Print a new manual session ID")
        action.set_defaults(func=cmd_record)

    sp = sub.add_parser("diff", help="diff against the last snapshot and print a summary")
    sp.add_argument("--campaign", required=True)
    identity = sp.add_mutually_exclusive_group()
    identity.add_argument("--session-id", help="Show this conversation's last completed session")
    identity.add_argument("--latest", action="store_true", help="Show the campaign's last completed session")
    sp.add_argument("--before", help="explicit before-snapshot file (default: prev/last)")
    sp.add_argument("--after", help="explicit after-snapshot file (default: snapshot now)")
    sp.add_argument("--json", action="store_true", help="emit structured changes + summary")
    sp.add_argument("--no-roll", action="store_true",
                    help="retained for compatibility; diff is always read-only")
    sp.set_defaults(func=cmd_diff)

    sp = sub.add_parser("diff-files", help="diff two snapshot files directly")
    sp.add_argument("before")
    sp.add_argument("after")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_diff_files)

    args = p.parse_args()
    try:
        return args.func(args)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"session_recap: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
