#!/usr/bin/env python3
"""
xp.py — D&D 5e XP calculation and award.

Codifies the full D&D 5e encounter XP tables (difficulty thresholds per level,
CR → XP, monster count multipliers, level advancement). Reads campaign character
files, updates XP, and pushes to the display sidebar.

Usage:
    # Preview calculation (no file changes):
    python3 systems/dnd5e/xp.py calc --level 3 --players 2 --difficulty hard --type combat
    python3 systems/dnd5e/xp.py calc --level 3 --players 2 --monsters "goblin:1/4:3,orc:1/2:2"

    # Award after a combat encounter — difficulty-rated:
    python3 systems/dnd5e/xp.py award \\
        --campaign my-campaign --characters "Aldric,Vesper" --difficulty hard --type combat

    # Award after a combat encounter — exact CR calculation (preferred):
    python3 systems/dnd5e/xp.py award \\
        --campaign my-campaign --characters "Aldric,Vesper" \\
        --monsters "goblin:1/4:3,orc:1/2:2"

    # Award for a qualifying non-combat encounter:
    python3 systems/dnd5e/xp.py award \\
        --campaign my-campaign --characters "Aldric,Vesper" \\
        --difficulty medium --type noncombat
"""

import sys
import re
import json
import datetime
import argparse
import subprocess
import pathlib
from fractions import Fraction

# ── Difficulty thresholds — XP per character per level (Easy/Medium/Hard/Deadly) ──
# Source: D&D 5e DMG encounter difficulty table.
# Both combat and non-combat encounters use this table; the GM rates the difficulty.
XP_THRESHOLDS: dict[int, tuple[int, int, int, int]] = {
    1:  (25,    50,    75,    100),
    2:  (50,    100,   150,   200),
    3:  (75,    150,   225,   400),
    4:  (125,   250,   375,   500),
    5:  (250,   500,   750,   1100),
    6:  (300,   600,   900,   1400),
    7:  (350,   750,   1100,  1700),
    8:  (450,   900,   1400,  2100),
    9:  (550,   1100,  1600,  2400),
    10: (600,   1200,  1900,  2800),
    11: (800,   1600,  2400,  3600),
    12: (1000,  2000,  3000,  4500),
    13: (1100,  2200,  3400,  5100),
    14: (1250,  2500,  3800,  5700),
    15: (1400,  2800,  4300,  6400),
    16: (1600,  3200,  4800,  7200),
    17: (2000,  3900,  5900,  8800),
    18: (2100,  4200,  6300,  9500),
    19: (2400,  4900,  7300,  10900),
    20: (2800,  5700,  8500,  12700),
}

# D&D Beyond Basic Rules (2024), DM's Toolbox, "XP Budget per Character".
# These are upper budgets. 2014 uses minimum difficulty thresholds.
XP_BUDGETS_2024 = {
    1: (50, 75, 100), 2: (100, 150, 200), 3: (150, 225, 400),
    4: (250, 375, 500), 5: (500, 750, 1100), 6: (600, 1000, 1400),
    7: (750, 1300, 1700), 8: (1000, 1700, 2100), 9: (1300, 2000, 2600),
    10: (1600, 2300, 3100), 11: (1900, 2900, 4100), 12: (2200, 3700, 4700),
    13: (2600, 4200, 5400), 14: (2900, 4900, 6200), 15: (3300, 5400, 7800),
    16: (3800, 6100, 9800), 17: (4500, 7200, 11700), 18: (5000, 8700, 14200),
    19: (5500, 10700, 17200), 20: (6400, 13200, 22000),
}

# ── XP by CR ─────────────────────────────────────────────────────────────────
CR_XP: dict[str, int] = {
    "0":   10,    "1/8": 25,    "1/4": 50,    "1/2": 100,
    "1":   200,   "2":   450,   "3":   700,   "4":   1100,
    "5":   1800,  "6":   2300,  "7":   2900,  "8":   3900,
    "9":   4700,  "10":  5900,  "11":  7200,  "12":  8400,
    "13":  10000, "14":  11500, "15":  13000, "16":  15000,
    "17":  18000, "18":  20000, "19":  22000, "20":  25000,
    "21":  33000, "22":  41000, "23":  50000, "24":  62000,
    "25":  75000, "26":  90000, "27":  105000,"28":  120000,
    "29":  135000,"30":  155000,
}

# ── Monster count → XP multiplier ─────────────────────────────────────────────
# Applied to total monster XP to reflect action economy advantage of groups.
MONSTER_MULTIPLIERS = (0.5, 1, 1.5, 2, 2.5, 3, 4, 5)
MONSTER_COUNTS = (1, 2, 6, 10, 14)

# ── Total XP required to reach each level ────────────────────────────────────
LEVEL_XP: dict[int, int] = {
    1: 0,       2: 300,    3: 900,    4: 2700,   5: 6500,
    6: 14000,   7: 23000,  8: 34000,  9: 48000,  10: 64000,
    11: 85000,  12: 100000,13: 120000,14: 140000, 15: 165000,
    16: 195000, 17: 225000,18: 265000,19: 305000, 20: 355000,
}

TIERS = {"2014": ("easy", "medium", "hard", "deadly"), "2024": ("low", "moderate", "high")}

# ── Path resolution ───────────────────────────────────────────────────────────
# Script lives at <skill-base>/systems/dnd5e/xp.py
_SKILL_BASE   = pathlib.Path(__file__).parent.parent.parent
_SCRIPTS_DIR  = _SKILL_BASE / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from gm import file_lock
from name_registry import lookup as registry_lookup
from paths import child_env, filesystem_name, find_campaign, validate_name, write_bytes_atomic
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from srd_cache import edition

DISPLAY_SCRIPT = _SKILL_BASE / "display" / "push_stats.py"


# ── Table helpers ─────────────────────────────────────────────────────────────

def _parse_monsters(value: str):
    monsters = []
    for entry in value.split(","):
        fields = [field.strip() for field in entry.split(":")]
        if len(fields) not in (2, 3) or not fields[0]:
            raise ValueError(f"Invalid monster entry {entry!r}. Use name:cr[:count].")
        name, cr = fields[:2]
        try:
            cr = str(Fraction(cr))
        except (ValueError, ZeroDivisionError):
            raise ValueError(f"Unknown CR {cr!r} for {name}") from None
        if cr not in CR_XP:
            raise ValueError(f"Unknown CR {cr!r} for {name}")
        count = int(fields[2]) if len(fields) == 3 else 1
        if count < 1:
            raise ValueError(f"Monster count for {name} must be positive")
        monsters.append((name, cr, count))
    return monsters


def _encounter(args, levels: list[int]) -> tuple[str, int]:
    rules = edition(getattr(args, "campaign", None), getattr(args, "ruleset", None))
    if not levels or any(lvl not in XP_THRESHOLDS for lvl in levels):
        raise ValueError("Provide at least one character of level 1–20")
    players = len(levels)
    tiers = TIERS[rules]
    table = XP_BUDGETS_2024 if rules == "2024" else XP_THRESHOLDS
    budgets = [sum(column) for column in zip(*(table[level] for level in levels))]
    if args.monsters:
        monsters = _parse_monsters(args.monsters)
        raw = sum(CR_XP[cr] * count for _, cr, count in monsters)
        if rules == "2014":
            count = sum(n for _, _, n in monsters)
            bracket = 1 + sum(count > limit for limit in MONSTER_COUNTS)
            multiplier = MONSTER_MULTIPLIERS[bracket + (players < 3) - (players >= 6)]
            adjusted = raw * multiplier
            difficulty = next((tier for tier, floor in reversed(list(zip(tiers, budgets)))
                               if adjusted >= floor), "trivial")
            print(f"  Raw {raw:,} × {multiplier:g} = Adjusted {adjusted:,} (difficulty only)")
        else:
            difficulty = next((tier for tier, ceiling in zip(tiers, budgets) if raw <= ceiling),
                              "above high")
            print(f"  Raw {raw:,} XP against party budgets " +
                  ", ".join(f"{tier} {budget:,}" for tier, budget in zip(tiers, budgets)))
        share = raw // players
    else:
        difficulty = args.difficulty
        if difficulty not in tiers:
            raise ValueError(f"Choose a D&D {rules} difficulty ({', '.join(tiers)}) or use --monsters")
        share = budgets[tiers.index(difficulty)] // players
    print(f"  D&D {rules} | Difficulty: {difficulty.upper()} | Per player: {share:,} XP")
    return difficulty, share


def _next_level_xp(level: int) -> int:
    return LEVEL_XP.get(level + 1, 999_999_999)


# ── Character file I/O ────────────────────────────────────────────────────────

def _find_char_path(campaign: str, name: str, *, include_retired=False) -> pathlib.Path:
    char_dir = find_campaign(campaign) / "characters"
    validate_name(name)
    for folder in (char_dir, char_dir / "retired") if include_retired else (char_dir,):
        exact = folder / filesystem_name(name.lower() + ".md")
        if exact.is_file():
            return exact
        sheets = sorted(folder.glob("*.md"))
        for path in sheets:
            if path.stem.casefold() == filesystem_name(name).casefold():
                return path
        # Renames and custom sheets can use a slug rather than the character's name.
        for path in sheets:
            heading = re.search(r"^#[ \t]+(.+)$", path.read_text(encoding="utf-8-sig"), re.MULTILINE)
            if heading and heading[1].strip().casefold() == name.casefold():
                return path
    raise FileNotFoundError(f"Character sheet for {name!r} not found in {char_dir}")



def _read_char(path: pathlib.Path) -> tuple[int, int]:
    """Returns (current_xp, level)."""
    text    = path.read_text(encoding="utf-8")
    xp_m    = re.search(r"\*\*XP:\*\*\s*(\d+)", text)
    level_m = re.search(r"\*\*Level:\*\*\s*(\d+)", text)
    return (int(xp_m.group(1)) if xp_m else 0,
            int(level_m.group(1)) if level_m else 1)


def _write_xp(path: pathlib.Path, new_xp: int, current_level: int) -> bool:
    """Update XP field; return True if level-up threshold crossed."""
    text     = path.read_text(encoding="utf-8")
    next_lvl = _next_level_xp(current_level)
    leveled  = new_xp >= next_lvl

    if leveled:
        new_next    = _next_level_xp(current_level + 1)
        replacement = f"**XP:** {new_xp} / {new_next} ⚠ LEVEL UP PENDING (Level {current_level + 1})"
    else:
        replacement = f"**XP:** {new_xp} / {next_lvl}"

    # subn, not sub. `updated == text` cannot tell "the regex did not match"
    # from "it matched and the rendered value did not change", and the second
    # is every award that leaves the total where it was. The substitution COUNT
    # is the only thing that answers "did the field exist", which is what a
    # warning here is actually about.
    #
    # The digits before the slash are optional because a fresh template sheet
    # holds "**XP:** / 2700". Requiring them meant the very first award against
    # a new character silently did nothing: re.sub returned the text unchanged,
    # it was written straight back, and the award was gone with no signal.
    updated, hits = re.subn(
        r"\*\*XP:\*\*\s*(?:\d+)?\s*/\s*\d+[^\n|]*", replacement, text, count=1
    )
    if hits == 0:
        print(
            f"xp.py: warning — no XP field found in {path.name}; "
            f"{new_xp} XP was NOT written",
            file=sys.stderr,
        )
    if hits:
        write_bytes_atomic(path, updated.encode("utf-8"))
    return leveled


def _push_display(name: str, new_xp: int, current_level: int) -> None:
    if not DISPLAY_SCRIPT.exists():
        return
    subprocess.run(
        [sys.executable, str(DISPLAY_SCRIPT),
         "--player", name, "--xp", str(new_xp), str(_next_level_xp(current_level))],
        capture_output=True, env=child_env(),
    )


# ── Subcommands ───────────────────────────────────────────────────────────────

def cmd_calc(args: argparse.Namespace) -> None:
    if args.characters:
        if not args.campaign:
            raise ValueError("Previewing character sheets requires --campaign")
        levels = [_read_char(_find_char_path(args.campaign, name.strip()))[1]
                  for name in args.characters.split(",")]
    else:
        if args.players < 1:
            raise ValueError("--players must be positive")
        levels = [args.level] * args.players
    _encounter(args, levels)


# ─── Award ledger ─────────────────────────────────────────────────────────────
#
# An award used to leave no trace except a number on a sheet. So when one did
# not happen — the GM moved to the next scene without running this, or the
# write was silently discarded — there was nothing to compare against and no
# way to find out except a player noticing weeks later that their total had not
# moved, by which point the encounters that should have fed it are gone.
#
# The ledger is append-only and additive: a new file per campaign, no existing
# format changed. `xp.py check` reconciles it against the sheets.

LEDGER_NAME = "xp-ledger.jsonl"


def _ledger_path(campaign: str) -> pathlib.Path:
    return find_campaign(campaign) / LEDGER_NAME


def _record_award(campaign: str, entries: list, note: str) -> None:
    """Append one line per character. Never raises — a ledger write must not
    cost a player their XP, which is already written by the time we get here."""
    try:
        path = _ledger_path(campaign)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="seconds")
        with open(path, "a", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps({
                    "at": stamp,
                    "character": e["name"],
                    "awarded": e["awarded"],
                    "total_after": e["total_after"],
                    "note": note,
                }, ensure_ascii=False) + "\n")
    except Exception as exc:                      # noqa: BLE001
        print(f"xp.py: warning — could not write the award ledger: {exc}",
              file=sys.stderr)


def _read_ledger(campaign: str) -> list:
    path = _ledger_path(campaign)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue                              # a torn line is not fatal
    return rows


def _ledger_character(campaign, name):
    """Resolve the recorded spelling through this campaign's rename history."""
    seen = set()
    while name not in seen:
        seen.add(name)
        entry = registry_lookup(name)
        if not entry:
            break
        canonical = entry["name"]
        if campaign in entry.get("currently_active_in", []):
            return canonical
        event = next((r for r in reversed(entry.get("retired_from", []))
                      if r["campaign"] == campaign), {})
        if not event.get("replaced_by"):
            return canonical
        name = event["replaced_by"]
    return name


def cmd_check(args: argparse.Namespace) -> None:
    """Reconcile the ledger against the sheets and report drift.

    This does NOT fill gaps. It answers "did every award we recorded actually
    land", which is the question nobody could ask before. Filling
    automatically would need to know which encounters happened, and nothing in
    the campaign format records that yet.
    """
    campaign = args.campaign
    rows = _read_ledger(campaign)
    if not rows:
        print(f"  No award ledger for '{campaign}' yet "
              f"({_ledger_path(campaign)}).")
        print("  It starts filling from the next `xp.py award`.")
        return

    by_char = {}
    names = {row.get("character", "?") for row in rows}
    canonical = {name: _ledger_character(campaign, name) for name in names}
    for row in rows:
        by_char.setdefault(canonical[row.get("character", "?")], []).append(row)

    print(f"\n  XP ledger — {campaign}  ({len(rows)} awards recorded)\n")
    drift = 0
    for name, entries in sorted(by_char.items()):
        last = entries[-1]
        expected = last.get("total_after")
        try:
            actual, _level = _read_char(_find_char_path(campaign, name, include_retired=True))
        except (FileNotFoundError, ValueError):
            print(f"    {name:<16} ledger says {expected}, no character file")
            drift += 1
            continue
        if expected is not None and actual != expected:
            # A sheet BELOW the ledger is the silent-discard case. A sheet
            # ABOVE it just means XP was awarded some other way, which is
            # normal and worth showing rather than flagging.
            marker = "  ← sheet is BEHIND the ledger" if actual < expected else ""
            print(f"    {name:<16} sheet {actual:<7} ledger {expected:<7}{marker}")
            if actual < expected:
                drift += 1
        else:
            print(f"    {name:<16} sheet {actual:<7} matches")
    print()
    if drift:
        print(f"  {drift} character(s) hold less XP than the ledger recorded.")
        print("  Re-run the missing award, or correct the sheet by hand.")
        sys.exit(1)
    print("  Every recorded award is reflected on its sheet.")


def cmd_award(args: argparse.Namespace) -> None:
    campaign   = args.campaign
    char_names = [c.strip() for c in args.characters.split(",")]
    if len({name.lower() for name in char_names}) != len(char_names):
        raise ValueError("Each character may appear only once per award")
    enc_type   = (args.type or ("combat" if args.monsters else "noncombat")).lower()

    chars = []
    for name in char_names:
        try:
            path = _find_char_path(campaign, name)
        except FileNotFoundError as e:
            print(f"  Error: {e}", file=sys.stderr); sys.exit(1)
        if not re.search(r"\*\*XP:\*\*\s*(?:\d+)?\s*/\s*\d+", path.read_text(encoding="utf-8")):
            raise ValueError(f"No writable XP field in {path.name}")
        if any(c["path"].samefile(path) for c in chars):
            raise ValueError(f"Party contains the same sheet twice: {path.name}")
        xp, level = _read_char(path)
        chars.append({"name": name, "xp": xp, "level": level, "path": path})

    diff, per_player = _encounter(args, [c["level"] for c in chars])

    print()
    any_levelup = False
    for c in chars:
        new_xp  = c["xp"] + per_player
        leveled = _write_xp(c["path"], new_xp, c["level"])
        # Each recorded row corresponds to a sheet that has already landed.
        _record_award(campaign, [{"name": c["name"], "awarded": per_player,
                                  "total_after": new_xp}], note=f"{diff} {enc_type}")
        _push_display(c["name"], new_xp, c["level"])

        next_lvl  = _next_level_xp(c["level"])
        remaining = max(0, next_lvl - new_xp)
        rem_note  = "" if leveled else f"  ({remaining:,} to Level {c['level'] + 1})"
        up_tag    = f"  ⚠ LEVEL {c['level'] + 1} UP!" if leveled else ""
        print(f"  {c['name']}: {c['xp']:,} + {per_player:,} = {new_xp:,} / {next_lvl:,}{rem_note}{up_tag}")
        if leveled:
            any_levelup = True

    if any_levelup:
        print("\n  Level-up pending — run /gm character level-up")


# ── Entry point ───────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="D&D 5e XP calculation and award.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    calc_p = sub.add_parser("calc", help="Preview XP — no files modified")
    calc_p.add_argument("--level",      type=int, default=1,  metavar="N")
    calc_p.add_argument("--players",    type=int, default=4,  metavar="N")
    calc_p.add_argument("-c", "--campaign", help="Use this campaign's ruleset")
    calc_p.add_argument("--ruleset", choices=TIERS, help="Preview using this edition")
    calc_p.add_argument("--characters", help="Preview using the named campaign sheets")
    calc_p.add_argument("--difficulty", choices=TIERS["2014"] + TIERS["2024"])
    calc_p.add_argument("--type",       choices=["combat", "noncombat"], default="combat")
    calc_p.add_argument("--monsters",   metavar="LIST",
                        help="name:cr:count,... e.g. 'goblin:1/4:3,orc:1/2:2'")

    award_p = sub.add_parser("award", help="Award XP — updates character files and display")
    award_p.add_argument("-c", "--campaign",   required=True, metavar="NAME")
    award_p.add_argument("--characters", required=True, metavar="NAMES",
                         help="Comma-separated names matching campaign character files")
    award_p.add_argument("--difficulty", choices=TIERS["2014"] + TIERS["2024"])
    award_p.add_argument("--type",       choices=["combat", "noncombat"])
    award_p.add_argument("--monsters",   metavar="LIST",
                         help="name:cr:count,... for exact CR-based calculation")

    check_p = sub.add_parser(
        "check", help="Reconcile the award ledger against the character sheets")
    check_p.add_argument("--campaign", required=True, metavar="NAME")

    args = parser.parse_args()
    try:
        if args.command == "calc":
            cmd_calc(args)
        elif args.command == "award":
            with file_lock(_ledger_path(args.campaign).with_suffix(".lock")):
                cmd_award(args)
        elif args.command == "check":
            if _ledger_path(args.campaign).is_file():
                with file_lock(_ledger_path(args.campaign).with_suffix(".lock")):
                    cmd_check(args)
            else:
                cmd_check(args)
        else:
            parser.print_help()
    except (ValueError, OSError) as exc:
        parser.exit(2, f"xp.py: {exc}\n")


if __name__ == "__main__":
    main()
