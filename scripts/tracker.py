#!/usr/bin/env python3
"""
tracker.py — session-state tracker for conditions, concentration, effects, and death saves

Stores state per-campaign. Outputs formatted status to terminal and pushes
condition updates to the display companion sidebar (via push_stats.py).

Usage:
    CAMPAIGN=my-campaign

    # Conditions (5e SRD: blinded, charmed, deafened, exhausted, frightened,
    #   grappled, incapacitated, invisible, paralyzed, petrified, poisoned,
    #   prone, restrained, stunned, unconscious)
    python3 tracker.py -c $CAMPAIGN condition add <entity> <condition>
    python3 tracker.py -c $CAMPAIGN condition remove <entity> <condition>
    python3 tracker.py -c $CAMPAIGN condition clear <entity>

    # Concentration (one spell at a time per caster; auto-clears previous)
    python3 tracker.py -c $CAMPAIGN concentrate <entity> "<spell name>"
    python3 tracker.py -c $CAMPAIGN concentrate <entity> break

    # Timed effects — duration formats: 10r (rounds), 60m (minutes), 8h (hours), indef
    python3 tracker.py -c $CAMPAIGN effect start <entity> "<spell>" <duration> [conc]
    python3 tracker.py -c $CAMPAIGN effect end   <entity> "<spell>"
    python3 tracker.py -c $CAMPAIGN effect tick  <entity>   # call on that entity's turn start
    python3 tracker.py -c $CAMPAIGN effect advance <time>   # in-game time passed: 30 / 30m / 8h

    # Minute and hour durations run on IN-GAME time, not the wall clock: they
    # count down only when the story spends time. calendar.py advance/rest
    # call `effect advance` for you; use it directly for time the calendar
    # does not track (a ten-minute search, a short walk).

    # Death saves (PC only — 3 successes = stable, 3 failures = dead)
    python3 tracker.py -c $CAMPAIGN saves <entity> success
    python3 tracker.py -c $CAMPAIGN saves <entity> failure
    python3 tracker.py -c $CAMPAIGN saves <entity> stable   # manually mark stable
    python3 tracker.py -c $CAMPAIGN saves <entity> reset    # regain consciousness

    # Status display
    python3 tracker.py -c $CAMPAIGN status [entity]   # all entities or one

    # Clear (end of encounter — wipes conditions and round-measured effects;
    #   minute/hour/indefinite effects and their concentration carry on; preserves saves)
    python3 tracker.py -c $CAMPAIGN clear [--all]     # --all wipes everything, saves included
"""

import json
import os
import sys
import argparse
import math
import pathlib
import re
import subprocess
import time

from paths import campaign_system, campaign_system_version, child_env, find_campaign

from datetime import datetime, timezone

_SCRIPTS_DIR = pathlib.Path(__file__).parent
_DISPLAY_DIR = _SCRIPTS_DIR.parent / "display"
PUSH_STATS = str(_DISPLAY_DIR / "push_stats.py")
SEND_PY    = str(_DISPLAY_DIR / "send.py")

LASTING_CONDITIONS = {"exhausted", "petrified"}

# Roll types an effect modifier can apply to via `--mod` / `--on`.
MODIFIER_TARGETS = ("attack", "save", "check", "damage")

# Condition pill colours are NOT set here. The display resolves them from
# the loaded system's `ui.json` (the conditions widget's `class_map`), and
# falls back to a built-in 5e map when a system declares none. A dict in
# this file would be read by nothing — see systems/UI-MANIFEST.md.


def _state_path(campaign: str) -> str:
    return str(find_campaign(campaign) / "tracker.json")


def _load(campaign: str) -> dict:
    path = _state_path(campaign)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(campaign: str, state: dict) -> None:
    path = pathlib.Path(_state_path(campaign))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _entity(state: dict, name: str) -> dict:
    """Get or create an entity entry."""
    key = name.lower()
    if key not in state:
        state[key] = {
            "name": name,
            "conditions": [],
            "exhaustion": 0,
            "concentration": None,
            "effects": [],
            "death_saves": {"successes": 0, "failures": 0, "stable": False},
        }
    state[key].setdefault("conditions", [])
    if "exhaustion" not in state[key]:
        state[key]["exhaustion"] = 1 if "exhausted" in state[key]["conditions"] else 0
    # Backfill effects key for older entries
    state[key].setdefault("effects", [])
    state[key]["effects"] = [_migrate(e) for e in state[key]["effects"]]
    return state[key]


def active_modifiers(campaign: str, entity_name: str, roll_type: str, system: str = "",
                     d20_test: bool = True) -> list:
    """[(label, '+1d4'), ...] for the entity's effects that apply to roll_type."""
    ent = _load(campaign).get(entity_name.lower())
    if not ent:
        return []
    out = []
    for e in ent.get("effects", []):
        mod = e.get("modifier")
        if mod and ("save" if roll_type == "death" else roll_type) in mod.get("applies", []):
            out.append((e["name"], mod["value"]))
    level = ent.get("exhaustion", int("exhausted" in ent.get("conditions", [])))
    if level and d20_test and roll_type in ("check", "save", "attack", "death") and (
            system or campaign_system(campaign)).lower() == "dnd5e":
        version = campaign_system_version(campaign, "2014")
        if version == "2024":
            out.append(("Exhaustion", str(-2 * level)))
        elif version == "2014" and (roll_type == "check" or level >= 3):
            out.append(("Exhaustion", "disadvantage"))
    return out


def _parse_duration(dur_str: str) -> "dict | None":
    """Parse a duration string into an effect dict fragment.
    Formats: 10r (rounds), 60m (minutes), 8h (hours), indef (indefinite).
    Returns None on bad input.
    """
    d = dur_str.strip().lower()
    if d.endswith("r"):
        try:
            return {"duration_type": "rounds", "duration_remaining": int(d[:-1])}
        except ValueError:
            return None
    elif d.endswith("m"):
        try:
            return {"duration_type": "minutes", "remaining_minutes": int(d[:-1])}
        except ValueError:
            return None
    elif d.endswith("h"):
        try:
            return {"duration_type": "hours", "remaining_minutes": int(d[:-1]) * 60}
        except ValueError:
            return None
    elif d == "indef":
        return {"duration_type": "indefinite"}
    return None


def _remaining_minutes(eff: dict) -> int:
    """In-game minutes left on a minute/hour effect.

    Effects written before durations moved to in-game time carry
    `started_at` + `duration_seconds` (wall clock). They are read as whatever
    the wall clock had left — what the old code would have shown — and
    `_migrate` stores that as in-game minutes on the next write.
    """
    if "remaining_minutes" in eff:
        return int(eff["remaining_minutes"])
    elapsed = time.time() - eff.get("started_at", time.time())
    left = max(0.0, eff.get("duration_seconds", 0) - elapsed)
    return math.ceil(left / 60)


def _migrate(eff: dict) -> dict:
    if eff.get("duration_type") in ("minutes", "hours") and "remaining_minutes" not in eff:
        eff = dict(eff)
        eff["remaining_minutes"] = _remaining_minutes(eff)
        eff.pop("started_at", None)
        eff.pop("duration_seconds", None)
    return eff


def _fmt_effect(eff: dict) -> str:
    """Return a short human-readable remaining-duration string."""
    dt = eff.get("duration_type", "indefinite")
    if dt == "rounds":
        r = eff.get("duration_remaining", 0)
        return f"{r} rnd"
    elif dt in ("minutes", "hours"):
        remaining = _remaining_minutes(eff)
        if remaining <= 0:
            return "expired"
        h, m = divmod(remaining, 60)
        if h:
            return f"{h}h {m}m"
        return f"{m}m"
    return "∞"


def _push_conditions(entity_name: str, conditions: list[str]) -> None:
    """Push condition list to display sidebar via push_stats.py."""
    cond_str = ",".join(conditions)
    try:
        subprocess.run(
            [sys.executable, PUSH_STATS, "--player", entity_name,
             "--conditions", cond_str],
            capture_output=True, timeout=3, env=child_env(),
        )
    except Exception:
        pass  # Display not running — fail silently


def _send_announce(msg: str) -> None:
    """Send a one-line announcement to the display companion."""
    try:
        subprocess.run(
            [sys.executable, SEND_PY, "--dice"],
            input=msg, text=True, encoding="utf-8",
            capture_output=True, timeout=3, env=child_env(),
        )
    except Exception:
        pass


# ─── Commands ────────────────────────────────────────────────────────────────

def cmd_effect(campaign: str, action: str, entity_name: str,
               spell: str = "", duration: str = "", is_conc: bool = False,
               mod: str = "", on: str = "") -> None:
    if action == "advance":
        minutes = parse_advance(entity_name)
        if minutes is None or minutes < 0:
            print(f"  error: bad time '{entity_name}' — use 30 / 30m / 8h")
            sys.exit(2)
        advance_time(campaign, minutes)
        return

    state = _load(campaign)
    ent   = _entity(state, entity_name)

    if action == "start":
        if not spell or not duration:
            print("  error: effect start requires <entity> <spell> <duration>")
            return
        dur = _parse_duration(duration)
        if dur is None:
            print(f"  error: bad duration '{duration}' — use 10r / 60m / 8h / indef")
            return

        effect = {"name": spell, "concentration": is_conc, **dur}
        if mod:
            applies = [t.strip().lower() for t in (on or "").split(",") if t.strip()]
            bad = [t for t in applies if t not in MODIFIER_TARGETS]
            if not applies or bad:
                print(f"  error: --mod needs --on with any of {', '.join(MODIFIER_TARGETS)}")
                sys.exit(2)
            if not re.match(r"^[+-](\d*d\d+|\d+)$", mod.strip().lower()):
                print(f"  error: bad modifier '{mod}' — use +1d4 / -1d4 / +2")
                sys.exit(2)
            effect["modifier"] = {"value": mod.strip().lower(), "applies": applies}

        # Replace any existing effect with same name
        ent["effects"] = [e for e in ent["effects"] if e["name"].lower() != spell.lower()]
        ent["effects"].append(effect)

        # Mirror concentration into the concentrate field
        if is_conc:
            old = ent.get("concentration")
            ent["concentration"] = spell
            if old and old.lower() != spell.lower():
                print(f"  {entity_name}: dropped concentration on '{old}'")
            _send_announce(f"{entity_name} — concentrating on {spell}")

        rem = _fmt_effect(effect)
        conc_tag = " [conc]" if is_conc else ""
        mod_tag = f" [{effect['modifier']['value']} on {', '.join(effect['modifier']['applies'])}]" if effect.get("modifier") else ""
        print(f"  + {entity_name}: {spell}{conc_tag}{mod_tag} · {rem}")
        _save(campaign, state)

    elif action == "end":
        if not spell:
            print("  error: effect end requires <entity> <spell>")
            return
        before = len(ent["effects"])
        removed = [e for e in ent["effects"] if e["name"].lower() == spell.lower()]
        ent["effects"] = [e for e in ent["effects"] if e["name"].lower() != spell.lower()]
        if not removed:
            print(f"  ({entity_name} has no active effect '{spell}')")
            _save(campaign, state)
            return
        was_conc = any(e.get("concentration") for e in removed)
        if was_conc and (ent.get("concentration") or "").lower() == spell.lower():
            ent["concentration"] = None
            _send_announce(f"{entity_name} — concentration on {spell} ends")
            print(f"  - {entity_name}: {spell} ends (concentration broken)")
        else:
            _send_announce(f"{entity_name} — {spell} ends")
            print(f"  - {entity_name}: {spell} ends")
        _save(campaign, state)

    elif action == "tick":
        # Advance one round for this entity — decrement rounds, flag expired
        effects = ent.get("effects", [])
        kept, expired = [], []
        time_expired = []

        for e in effects:
            dt = e.get("duration_type")
            if dt == "rounds":
                e = dict(e)
                e["duration_remaining"] = max(0, e.get("duration_remaining", 1) - 1)
                if e["duration_remaining"] <= 0:
                    expired.append(e)
                else:
                    kept.append(e)
            elif dt in ("minutes", "hours"):
                # In-game time, advanced by `effect advance` — a turn passing
                # does not spend it. Only an already-spent one expires here.
                if _remaining_minutes(e) <= 0:
                    time_expired.append(e)
                else:
                    kept.append(e)
            else:
                kept.append(e)

        all_expired = expired + time_expired
        ent["effects"] = kept

        if not all_expired and not kept:
            # Nothing to report
            _save(campaign, state)
            return

        # Print tick summary
        if kept:
            lines = [f"⧗ {e['name']} · {_fmt_effect(e)}" for e in kept]
            print(f"  {entity_name} — effects: {', '.join(lines)}")

        for e in all_expired:
            was_conc = e.get("concentration", False)
            spell_name = e["name"]
            if was_conc and (ent.get("concentration") or "").lower() == spell_name.lower():
                ent["concentration"] = None
                _send_announce(f"{entity_name} — {spell_name} expired (concentration ends)")
                print(f"  ! {entity_name}: {spell_name} EXPIRED — concentration ends")
            else:
                _send_announce(f"{entity_name} — {spell_name} expired")
                print(f"  ! {entity_name}: {spell_name} EXPIRED")

        _save(campaign, state)

    else:
        print(f"  error: unknown effect action '{action}' — use start / end / tick / advance")


# Seconds per combat round, for converting time spent outside combat into
# rounds on a round-measured effect. Six unless the system says otherwise.
ROUND_SECONDS = {"brp": 12}


def _round_seconds(campaign: str) -> int:
    try:
        from paths import campaign_system
        return ROUND_SECONDS.get(campaign_system(campaign), 6)
    except Exception:
        return 6


def parse_advance(amount: str) -> "int | None":
    """'30' / '30m' -> 30, '8h' -> 480. None on bad input."""
    a = str(amount).strip().lower()
    try:
        if a.endswith("h"):
            return int(a[:-1]) * 60
        if a.endswith("m"):
            return int(a[:-1])
        return int(a)
    except ValueError:
        return None


def advance_time(campaign: str, minutes: int, end_concentration: bool = False,
                 quiet: bool = False) -> dict:
    """Spend `minutes` of in-game time on every tracked effect.

    Minute/hour effects count down by `minutes`; round effects by the rounds
    that much time contains. Anything that reaches zero expires, and a
    concentration effect that expires ends the concentration it carried.
    Conditions and death saves are untouched — time passing does not cure
    them. `end_concentration` (a long rest: sleep ends concentration) ends
    every concentration effect and clears the concentration field.
    """
    state = _load(campaign)
    summary = {"expired": [], "running": 0}
    if not state or minutes < 0:
        return summary
    rounds = (minutes * 60) // _round_seconds(campaign)

    for ent in state.values():
        name = ent.get("name", "?")
        ent.setdefault("effects", [])
        kept = []
        for e in (_migrate(x) for x in ent["effects"]):
            dt = e.get("duration_type")
            expired = False
            if dt == "rounds":
                e["duration_remaining"] = max(0, e.get("duration_remaining", 0) - rounds)
                expired = e["duration_remaining"] <= 0
            elif dt in ("minutes", "hours"):
                e["remaining_minutes"] = max(0, _remaining_minutes(e) - minutes)
                expired = e["remaining_minutes"] <= 0
            if end_concentration and e.get("concentration"):
                expired = True
            if expired:
                summary["expired"].append((name, e["name"]))
                if e.get("concentration") and \
                        (ent.get("concentration") or "").lower() == e["name"].lower():
                    ent["concentration"] = None
                if not quiet:
                    print(f"  ! {name}: {e['name']} EXPIRED")
                    _send_announce(f"{name} — {e['name']} expired")
            else:
                kept.append(e)
        ent["effects"] = kept
        summary["running"] += len(kept)
        if end_concentration and ent.get("concentration"):
            if not quiet:
                print(f"  {name}: concentration on '{ent['concentration']}' ends")
            ent["concentration"] = None

    _save(campaign, state)
    if not quiet:
        print(f"  +{minutes} min in-game: {len(summary['expired'])} effect(s) "
              f"expired, {summary['running']} still running")
    return summary


def cmd_condition(campaign: str, entity_name: str, action: str, condition: str = "") -> None:
    state = _load(campaign)
    ent   = _entity(state, entity_name)
    conds = ent["conditions"]

    if action == "add" and condition.lower() in ("exhausted", "exhaustion"):
        ent["exhaustion"] = min(6, ent.get("exhaustion", 0) + 1)
        if "exhausted" not in conds:
            conds.append("exhausted")
            _push_conditions(entity_name, conds)
        _send_announce(f"{entity_name} → Exhaustion {ent['exhaustion']}")
        print(f"  + {entity_name}: exhaustion level {ent['exhaustion']}")
        if ent["exhaustion"] >= 6:
            print(f"  ✗ {entity_name}: exhaustion 6 — the character dies")

    elif action == "remove" and condition.lower() in ("exhausted", "exhaustion"):
        if ent.get("exhaustion", 0) <= 0:
            print(f"  ({entity_name} is not exhausted)")
        else:
            ent["exhaustion"] -= 1
            if ent["exhaustion"] == 0 and "exhausted" in conds:
                conds.remove("exhausted")
                _push_conditions(entity_name, conds)
            print(f"  - {entity_name}: exhaustion level {ent['exhaustion']}")

    elif action == "add":
        cond = condition.lower()
        if cond not in conds:
            conds.append(cond)
            _push_conditions(entity_name, conds)
            _send_announce(f"{entity_name} → {cond.capitalize()}")
            print(f"  + {entity_name}: {cond}")
        else:
            print(f"  (already has {cond})")

    elif action == "remove":
        cond = condition.lower()
        if cond in conds:
            conds.remove(cond)
            _push_conditions(entity_name, conds)
            _send_announce(f"{entity_name} — {cond.capitalize()} ends")
            print(f"  - {entity_name}: {cond} removed")
        else:
            print(f"  ({entity_name} does not have {cond})")

    elif action == "clear":
        if conds:
            _send_announce(f"{entity_name} — all conditions cleared")
        conds.clear()
        ent["exhaustion"] = 0
        _push_conditions(entity_name, [])
        print(f"  {entity_name}: conditions cleared")

    ent["conditions"] = conds
    _save(campaign, state)


def cmd_concentrate(campaign: str, entity_name: str, spell_or_break: str) -> None:
    state = _load(campaign)
    ent   = _entity(state, entity_name)

    if spell_or_break.lower() == "break":
        old = ent.get("concentration")
        ent["concentration"] = None
        if old:
            _send_announce(f"{entity_name} — concentration on {old} broken")
            print(f"  {entity_name}: concentration on '{old}' broken")
        else:
            print(f"  {entity_name}: was not concentrating")
    else:
        spell = spell_or_break
        old   = ent.get("concentration")
        ent["concentration"] = spell
        if old and old != spell:
            _send_announce(f"{entity_name} — {old} ends, concentrating on {spell}")
            print(f"  {entity_name}: dropped '{old}', now concentrating on '{spell}'")
        else:
            _send_announce(f"{entity_name} — concentrating on {spell}")
            print(f"  {entity_name}: concentrating on '{spell}'")

    _save(campaign, state)


def cmd_saves(campaign: str, entity_name: str, action: str) -> None:
    state = _load(campaign)
    ent   = _entity(state, entity_name)
    saves = ent["death_saves"]

    if action == "success":
        saves["successes"] = min(3, saves["successes"] + 1)
        if saves["successes"] >= 3:
            saves["stable"] = True
            msg = f"{entity_name} is STABLE (3 successes)"
            _send_announce(f"☑ {msg}")
            print(f"  ☑ {msg}")
        else:
            print(f"  {entity_name}: {saves['successes']} success(es), {saves['failures']} failure(s)")

    elif action == "failure":
        saves["failures"] = min(3, saves["failures"] + 1)
        if saves["failures"] >= 3:
            msg = f"{entity_name} — 3 FAILURES: character is DEAD"
            _send_announce(f"✗ {msg}")
            print(f"  ✗ {msg}")
        else:
            print(f"  {entity_name}: {saves['successes']} success(es), {saves['failures']} failure(s)")

    elif action == "stable":
        saves["stable"] = True
        _send_announce(f"{entity_name} stabilised")
        print(f"  {entity_name}: marked stable")

    elif action == "reset":
        saves.update({"successes": 0, "failures": 0, "stable": False})
        print(f"  {entity_name}: death saves reset (regained consciousness)")

    ent["death_saves"] = saves
    _save(campaign, state)


def cmd_status(campaign: str, filter_name: str = "") -> None:
    state = _load(campaign)
    if not state:
        print("  (no tracked entities)")
        return

    entities = list(state.values())
    if filter_name:
        entities = [e for e in entities if filter_name.lower() in e["name"].lower()]

    for ent in entities:
        name   = ent["name"]
        conds  = ent.get("conditions", [])
        conc   = ent.get("concentration")
        saves  = ent.get("death_saves", {})

        effects = ent.get("effects", [])
        parts = []
        if conds:
            lvl = ent.get("exhaustion", 0)
            parts.append("Conditions: " + ", ".join(
                (f"Exhausted ({lvl})" if c == "exhausted" and lvl else c.capitalize())
                for c in conds
            ))
        if conc:
            parts.append(f"Concentrating: {conc}")
        if effects:
            eff_strs = []
            for e in effects:
                rem = _fmt_effect(e)
                tag = " [conc]" if e.get("concentration") else ""
                mod = e.get("modifier")
                mod_tag = f" [{mod['value']} on {', '.join(mod['applies'])}]" if mod else ""
                eff_strs.append(f"{e['name']}{tag}{mod_tag} · {rem}")
            parts.append("Effects: " + ", ".join(eff_strs))
        s = saves.get("successes", 0)
        f = saves.get("failures", 0)
        if s or f:
            stable = " (stable)" if saves.get("stable") else ""
            parts.append(f"Death saves: {s}✓ {f}✗{stable}")

        if parts:
            print(f"  {name}:")
            for p in parts:
                print(f"    {p}")
        else:
            print(f"  {name}: clean")


def _is_dead(ent: dict) -> bool:
    return ent.get("death_saves", {}).get("failures", 0) >= 3 or ent.get("exhaustion", 0) >= 6


def _is_down(ent: dict) -> bool:
    """At 0 HP as far as the tracker can tell: dying, stable, or unconscious."""
    s = ent.get("death_saves", {})
    return (
        _is_dead(ent)
        or bool(s.get("stable"))
        or bool(s.get("successes", 0))
        or bool(s.get("failures", 0))
        or "unconscious" in ent.get("conditions", [])
    )


def cmd_clear(campaign: str, clear_all: bool = False) -> None:
    """End-of-encounter reset.

    Round-measured effects are combat-scale and end with the fight. Effects
    measured in minutes or hours, plus lasting conditions (exhausted, petrified),
    outlast a fight unless `--all` is explicitly passed. `--all` clears effects
    and resets death saves (never erasing 3-failure death / exhaustion 6).
    """
    state = _load(campaign)
    kept_total = 0
    for ent in state.values():
        _entity(state, ent["name"])
        if clear_all:
            ent["conditions"] = []
            ent["effects"] = []
            if not _is_dead(ent):
                ent["exhaustion"] = 0
                ent["death_saves"] = {"successes": 0, "failures": 0, "stable": False}
        else:
            ent["conditions"] = [c for c in ent.get("conditions", []) if c in LASTING_CONDITIONS]
            ent["effects"] = [_migrate(e) for e in ent.get("effects", [])
                              if e.get("duration_type") != "rounds"]
        kept_total += len(ent["effects"])
        held = {e["name"].lower() for e in ent["effects"] if e.get("concentration")}
        if (ent.get("concentration") or "").lower() not in held:
            ent["concentration"] = None
        _push_conditions(ent["name"], ent["conditions"])
    _save(campaign, state)
    scope = "all state" if clear_all else "conditions and concentration"
    print(f"  Cleared {scope} for {len(state)} entities.")
    if kept_total:
        print(f"  {kept_total} minute/hour effect(s) still running on in-game time.")


REST_MINUTES = {"short": 60, "long": 480}


def cmd_rest(campaign: str, rest_type: str, advance: bool = True, unfed=(), ineligible=()) -> None:
    """Rest bookkeeping: advance time, drop concentration and 1 exhaustion on long rest."""
    system = campaign_system(campaign).lower()
    if advance:
        advance_time(campaign, REST_MINUTES[rest_type],
                     end_concentration=(rest_type == "long" and system == "dnd5e"))
    if rest_type != "long":
        print("  Short rest: 1 hour passed; effects kept running.")
        return
    if system != "dnd5e":
        print(f"  Long rest: 8 hours passed. Apply {system} recovery to the character sheets.")
        return
    skip = {name.casefold() for name in ineligible}
    if campaign_system_version(campaign, "2014") == "2014":
        skip.update(name.casefold() for name in unfed)
    state = _load(campaign)
    for ent in state.values():
        _entity(state, ent["name"])
        name = ent["name"]
        if _is_dead(ent) or name.casefold() in skip:
            continue
        if _is_down(ent):
            print(f"  {name}: at 0 HP — no long-rest exhaustion recovery until at least 1 HP")
            continue
        if ent.get("exhaustion", 0) > 0:
            ent["exhaustion"] -= 1
            if ent["exhaustion"] == 0 and "exhausted" in ent["conditions"]:
                ent["conditions"].remove("exhausted")
                _push_conditions(name, ent["conditions"])
            print(f"  {name}: exhaustion {ent['exhaustion'] + 1} → {ent['exhaustion']}")
    _save(campaign, state)
    print("  Long rest: 8 hours passed.")


# ─── Main ────────────────────────────────────────────────────────────────────

def main() -> None:
    p = argparse.ArgumentParser(description="Session condition/death-save tracker.")
    p.add_argument("-c", "--campaign", required=True, metavar="NAME",
                   help="Campaign name")
    sub = p.add_subparsers(dest="cmd")

    # effect
    eff = sub.add_parser("effect", help="Track timed effects (rounds/minutes/hours/indefinite)")
    eff.add_argument("action", choices=["start", "end", "tick", "advance"])
    eff.add_argument("entity", help="Entity name (for advance: the time, e.g. 30 / 30m / 8h)")
    eff.add_argument("spell", nargs="?", default="",
                     help="Spell or ability name")
    eff.add_argument("duration", nargs="?", default="",
                     help="Duration: 10r / 60m / 8h / indef")
    eff.add_argument("conc", nargs="?", default="",
                     help="Pass 'conc' to mark as concentration")
    eff.add_argument("--mod", default="",
                     help="Typed modifier the effect grants, e.g. +1d4 (Bless) or -1d4 (Bane)")
    eff.add_argument("--on", default="",
                     help=f"Roll types the modifier applies to: {', '.join(MODIFIER_TARGETS)}")

    # rest
    rst = sub.add_parser("rest", help="Advance in-game time for a rest and apply bookkeeping")
    rst.add_argument("type", choices=["short", "long"])
    rst.add_argument("--unfed", action="append", default=[], metavar="NAME",
                     help="2014 D&D: this character lacked food or water")
    rst.add_argument("--ineligible", action="append", default=[], metavar="NAME",
                     help="Character received no rest benefit (e.g. started at 0 HP)")

    # condition
    cond = sub.add_parser("condition", help="Add/remove/clear conditions")
    cond.add_argument("action", choices=["add", "remove", "clear"])
    cond.add_argument("entity")
    cond.add_argument("condition", nargs="?", default="")

    # concentrate
    conc = sub.add_parser("concentrate", help="Track spell concentration")
    conc.add_argument("entity")
    conc.add_argument("spell", help="Spell name, or 'break' to end concentration")

    # saves
    sav = sub.add_parser("saves", help="Track death saving throws")
    sav.add_argument("entity")
    sav.add_argument("action", choices=["success", "failure", "stable", "reset"])

    # status
    stat = sub.add_parser("status", help="Show current tracking state")
    stat.add_argument("entity", nargs="?", default="")

    # clear
    clr = sub.add_parser("clear", help="Clear encounter state")
    clr.add_argument("--all", action="store_true",
                     help="Also clear death saves (never a dead character's)")

    args = p.parse_args()

    if args.cmd == "effect" and args.action == "advance":
        minutes = parse_advance(args.entity)
        if minutes is None or minutes < 0:
            print(f"  error: bad time '{args.entity}' — use 30 / 30m / 8h")
            sys.exit(2)
        advance_time(args.campaign, minutes)
    elif args.cmd == "effect":
        cmd_effect(args.campaign, args.action, args.entity,
                   spell=args.spell, duration=args.duration,
                   is_conc=(args.conc.lower() == "conc"),
                   mod=args.mod, on=args.on)
    elif args.cmd == "rest":
        cmd_rest(args.campaign, args.type, unfed=args.unfed, ineligible=args.ineligible)
    elif args.cmd == "condition":
        cmd_condition(args.campaign, args.entity, args.action, args.condition)
    elif args.cmd == "concentrate":
        cmd_concentrate(args.campaign, args.entity, args.spell)
    elif args.cmd == "saves":
        cmd_saves(args.campaign, args.entity, args.action)
    elif args.cmd == "status":
        cmd_status(args.campaign, args.entity)
    elif args.cmd == "clear":
        cmd_clear(args.campaign, getattr(args, "all", False))
    else:
        p.print_help()


if __name__ == "__main__":
    main()
