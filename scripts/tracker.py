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
    python3 tracker.py -c $CAMPAIGN effect start <target> "<spell>" <duration> [conc --source <caster>]
    python3 tracker.py -c $CAMPAIGN effect end   <entity> "<spell>"
    python3 tracker.py -c $CAMPAIGN effect round <number>   # just-completed combat round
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
import contextlib
import math
import pathlib
import re
import subprocess
import time

from paths import campaign_system, campaign_system_version, child_env, find_campaign, runtime_dir, write_json

from gm import file_lock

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


def tracker_lock(campaign: str):
    return file_lock(pathlib.Path(_state_path(campaign)).with_suffix(".lock"))


class _TrackerState(dict):
    # The empty key cannot be an entity name. Keep old flat entity lookups intact.
    completed_round = 0


def _load(campaign: str) -> dict:
    path = _state_path(campaign)
    try:
        with open(path, encoding="utf-8") as f:
            state = _TrackerState(json.load(f))
            state.completed_round = state.pop("", 0)
            for entity in state.values():
                if "effects" in entity:
                    entity["effects"] = [_migrate(effect) for effect in entity["effects"]]
            return state
    except FileNotFoundError:
        return _TrackerState()


def _save(campaign: str, state: dict) -> None:
    path = pathlib.Path(_state_path(campaign))
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(state)
    if getattr(state, "completed_round", 0):
        payload[""] = state.completed_round
    write_json(path, payload)
    if (runtime_dir() / "display-instance.json").is_file():
        try:
            subprocess.run([sys.executable, PUSH_STATS, "--json",
                            json.dumps({"expected_campaign": campaign, "refresh_effects": True})],
                           capture_output=True, timeout=3, env=child_env())
        except (OSError, subprocess.TimeoutExpired):
            pass


def _entity(state: dict, name: str) -> dict:
    """Get or create an entity entry."""
    if not name.strip():
        raise ValueError("A tracker entity needs a name")
    key = name.lower()
    if key not in state:
        state[key] = {
            "name": name,
            "conditions": [],
            "exhaustion": 0,
            "concentration": None,
            "effects": [],
            "effect_round": getattr(state, "completed_round", 0),
            "death_saves": {"successes": 0, "failures": 0, "stable": False},
        }
    state[key].setdefault("conditions", [])
    if "exhaustion" not in state[key]:
        state[key]["exhaustion"] = 1 if "exhausted" in state[key]["conditions"] else 0
    # Backfill effects key for older entries
    state[key].setdefault("effects", [])
    return state[key]


def rename_entity(campaign: str, old: str, new: str, *, check_only=False) -> None:
    """Move the actor and their concentration grants while the caller holds tracker_lock."""
    state = _load(campaign)
    old_key, new_key = old.lower(), new.lower()
    if old_key != new_key and new_key in state:
        raise ValueError(f"A different tracked entity already uses {new!r}")
    if check_only:
        return
    actor = state.pop(old_key, None)
    if actor is not None:
        actor["name"] = new
        state[new_key] = actor
    changed = actor is not None
    for target in state.values():
        for effect in target.get("effects", []):
            if (effect.get("source") or "").lower() == old_key:
                effect["source"] = new
                changed = True
    if changed:
        _save(campaign, state)


def active_modifiers(campaign: str, entity_name: str, roll_type: str, system: str = "",
                     d20_test: bool = True) -> list:
    """[(label, '+1d4'), ...] for the entity's effects that apply to roll_type."""
    state = _load(campaign)
    ent = state.get(entity_name.lower())
    if not ent:
        return []
    out = []
    active_names = set()
    for e in reversed(ent.get("effects", [])):
        if e.get("concentration"):
            caster = state.get(_source(e, ent), {})
            if (caster.get("concentration") or "").casefold() != e["name"].casefold():
                continue
        if e.get("duration_type") in ("minutes", "hours") and _remaining_seconds(e) == 0:
            continue
        if e.get("duration_type") == "rounds" and not e.get("duration_remaining", 0):
            continue
        mod = e.get("modifier")
        if mod and ("save" if roll_type == "death" else roll_type) in mod.get("applies", []):
            key = e["name"].casefold()
            if key not in active_names:
                out.append((e["name"], mod["value"]))
                active_names.add(key)
    out.reverse()
    level = ent.get("exhaustion", int("exhausted" in ent.get("conditions", [])))
    if level and d20_test and roll_type in ("check", "save", "attack", "death") and (
            system or campaign_system(campaign)).lower() == "dnd5e":
        version = campaign_system_version(campaign, "2014")
        if version == "2024":
            out.append(("Exhaustion", str(-2 * level)))
        elif version == "2014" and (roll_type == "check" or level >= 3):
            out.append(("Exhaustion", "disadvantage"))
    return out


def _parse_duration(value: str):
    value = value.strip().lower()
    if value == "indef":
        return {"duration_type": "indefinite"}
    match = re.fullmatch(r"([1-9][0-9]*)([rmh])", value)
    if not match:
        return None
    count, unit = int(match[1]), match[2]
    if unit == "r":
        return {"duration_type": "rounds", "duration_remaining": count}
    minutes = count * (60 if unit == "h" else 1)
    return {"duration_type": "hours" if unit == "h" else "minutes",
            "remaining_minutes": minutes, "remaining_seconds": minutes * 60}


def _remaining_seconds(effect: dict) -> int:
    if "remaining_seconds" in effect:
        return max(0, int(effect["remaining_seconds"]))
    if "remaining_minutes" in effect:
        return max(0, int(effect["remaining_minutes"]) * 60)
    # Preserve the time left on a legacy wall-clock save, then freeze it on write.
    elapsed = max(0, time.time() - effect.get("started_at", time.time()))
    return max(0, math.ceil(effect.get("duration_seconds", 0) - elapsed))


def _remaining_minutes(effect: dict) -> int:
    return math.ceil(_remaining_seconds(effect) / 60)


def _migrate(effect: dict) -> dict:
    if effect.get("duration_type") in ("minutes", "hours") and "remaining_seconds" not in effect:
        effect = dict(effect)
        effect["remaining_seconds"] = _remaining_seconds(effect)
        effect["remaining_minutes"] = _remaining_minutes(effect)
        effect.pop("started_at", None)
        effect.pop("duration_seconds", None)
    return effect


def _fmt_effect(effect: dict) -> str:
    if effect.get("duration_type") == "rounds":
        return f"{effect.get('duration_remaining', 0)} rnd"
    if effect.get("duration_type") in ("minutes", "hours"):
        minutes, seconds = divmod(_remaining_seconds(effect), 60)
        hours, minutes = divmod(minutes, 60)
        return " ".join(f"{n}{unit}" for n, unit in ((hours, "h"), (minutes, "m"), (seconds, "s")) if n) or "expired"
    return "∞"


def _source(effect: dict, target: dict) -> str:
    return (effect.get("source") or target["name"]).lower()


def _set_concentration(state: dict, caster: dict, spell) -> None:
    """Remove grants from a previous spell, including grants on other targets."""
    owner = caster["name"].lower()
    for target in state.values():
        target["effects"] = [
            e for e in target.get("effects", []) if not (
                e.get("concentration") and _source(e, target) == owner
                and (not spell or e["name"].casefold() != spell.casefold()))]
    caster["effects_managed"] = True
    caster["concentration"] = spell


def _release_last_grants(state: dict, removed: set) -> None:
    """A spell no longer has a tracked target after the last grant ends."""
    for target in state.values():
        for e in target.get("effects", []):
            if e.get("concentration"):
                removed.discard((_source(e, target), e["name"].casefold()))
    for owner, spell in removed:
        caster = state.get(owner)
        if caster and (caster.get("concentration") or "").casefold() == spell:
            caster["concentration"] = None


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
               mod: str = "", on: str = "", source: str = "") -> None:
    if action == "advance":
        minutes = parse_advance(entity_name)
        if minutes is None or minutes < 0:
            raise SystemExit(f"Invalid game time {entity_name!r}; use 30 / 30m / 8h")
        advance_time(campaign, minutes)
        return

    state = _load(campaign)
    if action in ("round", "tick"):
        seconds = _round_seconds(campaign)
        if action == "round":
            if not entity_name.isdecimal() or int(entity_name) < 1:
                raise SystemExit("Provide the completed round number (1 or higher)")
            completed = int(entity_name)
            state.completed_round = max(state.completed_round, completed)
            # A retry, or a turn already advanced with the legacy tick command,
            # spends no extra time on that combatant.
            elapsed = {}
            for name, ent in state.items():
                previous = ent.get("effect_round", 0)
                elapsed[name] = max(0, completed - previous) * seconds
                ent["effect_round"] = max(previous, completed)
        else:
            if state.completed_round:
                print(f"  Party clock is at completed round {state.completed_round}. Use effect round for the next round.")
                return
            ent = _entity(state, entity_name)
            ent["effect_round"] = ent.get("effect_round", 0) + 1
            elapsed = {entity_name.lower(): seconds}
        _spend_time(state, elapsed, seconds)
        _save(campaign, state)
        return

    ent = _entity(state, entity_name)
    ent["effects_managed"] = True
    if action == "start":
        dur = _parse_duration(duration)
        if not spell or not dur:
            raise SystemExit("effect start requires a spell and a duration: 10r / 60m / 8h / indef")
        if source and not is_conc:
            raise SystemExit("--source requires a concentration effect (conc)")
        effect = {"name": spell, "concentration": is_conc, **dur}
        if mod:
            applies = [t.strip().lower() for t in on.split(",") if t.strip()]
            if not applies or any(t not in MODIFIER_TARGETS for t in applies):
                print(f"  error: --mod needs --on with any of {', '.join(MODIFIER_TARGETS)}")
                sys.exit(2)
            if not re.fullmatch(r"[+-](?:[0-9]*d[1-9][0-9]*|[0-9]+)", mod.strip().lower()):
                print(f"  error: bad modifier '{mod}' — use +1d4 / -1d4 / +2")
                sys.exit(2)
            effect["modifier"] = {"value": mod.strip().lower(), "applies": applies}
        owner = (source or entity_name).lower()
        if is_conc:
            caster = _entity(state, source or entity_name)
            _set_concentration(state, caster, spell)
            effect["source"] = caster["name"]
            _send_announce(f"{caster['name']} — concentrating on {spell}")
        ent["effects"] = [e for e in ent["effects"] if not (
            e["name"].casefold() == spell.casefold() and
            bool(e.get("concentration")) == is_conc and
            (not is_conc or _source(e, ent) == owner))]
        ent["effects"].append(effect)
        print(f"  + {entity_name}: {spell} · {_fmt_effect(effect)}")
    elif action == "end":
        if not spell:
            raise SystemExit("effect end requires a spell")
        removed = [e for e in ent["effects"] if e["name"].casefold() == spell.casefold()
                   and (not source or (e.get("concentration") and _source(e, ent) == source.lower()))]
        ent["effects"] = [e for e in ent["effects"] if e not in removed]
        _release_last_grants(state, {(_source(e, ent), e["name"].casefold())
                                     for e in removed if e.get("concentration")})
        print(f"  {entity_name}: {spell} {'ends' if removed else '(no matching effect)'}")
        if removed:
            _send_announce(f"{entity_name} — {spell} ends")
    _save(campaign, state)


# Seconds per combat round, for converting time spent outside combat into
# rounds on a round-measured effect. Six unless the system says otherwise.
ROUND_SECONDS = {"brp": 12}


def _round_seconds(campaign: str) -> int:
    return ROUND_SECONDS.get(campaign_system(campaign).lower(), 6)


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


def _spend_time(state: dict, elapsed: dict, round_seconds: int,
                end_concentration: bool = False, quiet: bool = False) -> dict:
    expired, removed = [], set()
    for key, seconds in elapsed.items():
        ent = state[key]
        kept = []
        if ent.get("effects") or ent.get("concentration"):
            ent["effects_managed"] = True
        for effect in map(_migrate, ent.get("effects", [])):
            done = end_concentration and effect.get("concentration")
            unit = effect.get("duration_type")
            if unit == "rounds":
                left = max(0, effect.get("duration_remaining", 0) - seconds // round_seconds)
                effect["duration_remaining"] = left
                done = done or left == 0
            elif unit in ("minutes", "hours"):
                left = max(0, _remaining_seconds(effect) - seconds)
                effect.update(remaining_seconds=left, remaining_minutes=math.ceil(left / 60))
                done = done or left == 0
            if not done:
                kept.append(effect)
                continue
            if effect.get("concentration"):
                removed.add((_source(effect, ent), effect["name"].casefold()))
            expired.append((ent["name"], effect["name"]))
            if not quiet:
                print(f"  ! {ent['name']}: {effect['name']} EXPIRED")
                _send_announce(f"{ent['name']} — {effect['name']} expired")
        ent["effects"] = kept
        if end_concentration:
            ent["concentration"] = None
    _release_last_grants(state, removed)
    return {"expired": expired, "running": sum(len(e.get("effects", [])) for e in state.values())}


def advance_time(campaign: str, minutes: int, end_concentration: bool = False,
                 quiet: bool = False) -> dict:
    state = _load(campaign)
    if not state or minutes < 0:
        return {"expired": [], "running": 0}
    summary = _spend_time(state, dict.fromkeys(state, minutes * 60), _round_seconds(campaign),
                          end_concentration, quiet)
    _save(campaign, state)
    if not quiet:
        print(f"  +{minutes} min in-game: {len(summary['expired'])} effect(s) "
              f"expired, {summary['running']} still running")
    return summary


def cmd_condition(campaign: str, entity_name: str, action: str, condition: str = "") -> None:
    state = _load(campaign)
    ent   = _entity(state, entity_name)
    conds = ent["conditions"]

    if (action == "add" and ent.get("concentration") and campaign_system(campaign) == "dnd5e"
            and condition.lower() in {"incapacitated", "paralyzed", "petrified", "stunned", "unconscious"}):
        _set_concentration(state, ent, None)
    if action == "add" and condition.lower() in ("exhausted", "exhaustion"):
        ent["exhaustion"] = min(6, ent.get("exhaustion", 0) + 1)
        if "exhausted" not in conds:
            conds.append("exhausted")
            _push_conditions(entity_name, conds)
        _send_announce(f"{entity_name} → Exhaustion {ent['exhaustion']}")
        print(f"  + {entity_name}: exhaustion level {ent['exhaustion']}")
        if ent["exhaustion"] >= 6:
            _set_concentration(state, ent, None)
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
        _set_concentration(state, ent, None)
        if old:
            _send_announce(f"{entity_name} — concentration on {old} broken")
            print(f"  {entity_name}: concentration on '{old}' broken")
        else:
            print(f"  {entity_name}: was not concentrating")
    else:
        spell = spell_or_break
        old   = ent.get("concentration")
        _set_concentration(state, ent, spell)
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
            _set_concentration(state, ent, None)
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
    state.completed_round = 0
    kept_total = 0
    for ent in state.values():
        _entity(state, ent["name"])
        if ent.get("effects") or ent.get("concentration"):
            ent["effects_managed"] = True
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
        ent["effect_round"] = 0
        _push_conditions(ent["name"], ent["conditions"])
    held = {(_source(e, ent), e["name"].casefold()) for ent in state.values()
            for e in ent["effects"] if e.get("concentration")}
    for key, ent in state.items():
        if (key, (ent.get("concentration") or "").casefold()) not in held:
            ent["concentration"] = None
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
    eff.add_argument("action", choices=["start", "end", "round", "tick", "advance"])
    eff.add_argument("entity", help="Entity name (for advance: the time, e.g. 30 / 30m / 8h)")
    eff.add_argument("spell", nargs="?", default="",
                     help="Spell or ability name")
    eff.add_argument("duration", nargs="?", default="",
                     help="Duration: 10r / 60m / 8h / indef")
    eff.add_argument("conc", nargs="?", default="",
                     help="Pass 'conc' to mark as concentration")
    eff.add_argument("--source", default="", help="Concentrating caster (defaults to the target)")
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

    argv = sys.argv[1:]
    # argparse treats a detached negative dice expression as another flag.
    for i in range(len(argv) - 1):
        if argv[i] == "--mod" and re.fullmatch(r"-[0-9]*[dD][0-9]+", argv[i + 1]):
            argv[i:i + 2] = ["--mod=" + argv[i + 1]]
            break
    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return
    try:
        with (contextlib.nullcontext() if args.cmd == "status" else tracker_lock(args.campaign)):
            _run(args)
    except (OSError, ValueError) as exc:
        p.exit(2, f"tracker.py: {exc}\n")


def _run(args):
    if args.cmd == "effect":
        cmd_effect(args.campaign, args.action, args.entity,
                   spell=args.spell, duration=args.duration,
                   is_conc=(args.conc.lower() == "conc"),
                   mod=args.mod, on=args.on, source=args.source)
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


if __name__ == "__main__":
    main()
