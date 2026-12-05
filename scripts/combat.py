#!/usr/bin/env python3
"""
combat.py — combat tracker (initiative, attack resolution)

Usage:
    python3 combat.py init <combatants_json> [-c CAMPAIGN | --system NAME]
        Orders all combatants by the system's initiative rule and prints turn
        order. combatants_json: JSON array of
        {"name": str, "hp": int, "ac": int, "type": "pc"|"npc", <stat>}
        where <stat> is the system's initiative statistic:
            dnd5e  "dex_mod"     d20 + DEX modifier
            pf2e   "perception"  d20 + Perception modifier; give a combatant
                                 "init_mod" (and "init_label") to roll another
                                 skill instead, e.g. Stealth for an ambusher
            brp    "dex"         no roll; DEX rank, highest first
            cwn    "dex_mod"     1d8 + DEX modifier, PCs win ties (the
                                 SRD's individual-initiative option)

    python3 combat.py tracker <state_json>
        Prints the current combat tracker table from a JSON state blob.

    python3 combat.py attack --atk <bonus> --ac <target_ac> --dmg <notation> [--crit]
                             [-c CAMPAIGN | --system NAME]
        Resolves a single attack roll and damage. --crit makes a hit a
        critical hit (an attack on a paralysed target from within reach, an
        expanded critical range the GM has already checked).

        cwn only: [--trauma <die>/x<rating>] [--tt <trauma target>] [--shock <pts>/<ac>]
        --trauma rolls the weapon's Trauma Die on a hit against --tt (default
        6, an unarmoured human); at or over it the damage is multiplied by the
        rating. --shock applies the weapon's Shock on a miss when --ac is at or
        under its AC ("2/13", or "5/-" for any AC), and is the floor of a hit.
        --crit makes the hit Traumatic (an Execution Attack) and needs --trauma.

The system is read from `**System Module:**` in the campaign's state.md (the
resolution scripts/paths.py uses everywhere else), or given with --system. With
neither, it is dnd5e.

Input / Output is JSON-friendly so the GM agent can pipe state between turns.

Example:
    python3 combat.py init '[{"name":"Flerb","dex_mod":0,"hp":12,"ac":16,"type":"pc"},
                              {"name":"Goblin","dex_mod":1,"hp":7,"ac":15,"type":"npc"}]'
"""

import json
import os
import pathlib
import re
import secrets
import sys

try:
    from paths import resolve_system
except ImportError:              # imported from outside scripts/
    def resolve_system(campaign="", override="", default="dnd5e"):
        return (override or default).strip().lower()

_MASTER_DIR = pathlib.Path(__file__).resolve().parent.parent / "systems" / "dnd5e"
if str(_MASTER_DIR) not in sys.path:
    sys.path.insert(0, str(_MASTER_DIR))
try:
    from mastery import MASTERY_PROPERTIES, apply_mastery, list_masteries
except ImportError:
    MASTERY_PROPERTIES = {}
    def apply_mastery(*args, **kwargs):
        raise CombatError("systems/dnd5e/mastery.py not available")
    def list_masteries():
        return "systems/dnd5e/mastery.py not available"

try:
    from dice import pf2e_degree, PF2E_DEGREES
except ImportError:
    import importlib.util as _ilu
    import pathlib as _pl
    _spec = _ilu.spec_from_file_location("dice", _pl.Path(__file__).with_name("dice.py"))
    _dice = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_dice)
    pf2e_degree, PF2E_DEGREES = _dice.pf2e_degree, _dice.PF2E_DEGREES


def _d(sides: int) -> int:
    # secrets, like the display's own roller: game dice should not come from a
    # seedable, predictable generator.
    return secrets.randbelow(sides) + 1


def roll(n, sides):
    return [_d(sides) for _ in range(n)]


def dice(notation: str) -> tuple[int, list[int]]:
    """Parse NdS+M notation, return (total, individual_rolls)."""
    m = re.match(r'^(\d*)d(\d+)([+-]\d+)?$', notation.strip().lower())
    if not m:
        raise ValueError(f"Bad dice notation: {notation}")
    n = int(m.group(1)) if m.group(1) else 1
    s = int(m.group(2))
    mod = int(m.group(3)) if m.group(3) else 0
    rolls = roll(n, s)
    return sum(rolls) + mod, rolls


# ── Per-system initiative ─────────────────────────────────────────────────────
#
# One row per system module. Supporting a new system's initiative is adding a
# row here; nothing below branches on a system name except through this table
# and ATTACK_RESOLVERS.
#
#   die       sides of the initiative die, or None when the order is a straight
#             ranking by the stat with no roll (BRP: DEX rank)
#   stat      the combatant JSON key added to the die, or ranked by
#   label     how the stat is named in the printout ("" prints the bare number)
#   ties      how equal results are ordered:
#               "stat"        higher stat first, then input order
#               "foes_first"  anything that is not a PC goes before a PC
#               "pcs_first"   PCs go before anything that is not a PC
#               "none"        input order (simultaneous, or the GM's call)
#   choose    True when the rules let the GM roll a different statistic for a
#             particular combatant, carried as "init_mod" / "init_label"
#   required  True to refuse a combatant with no `stat` rather than treat it as 0
INITIATIVE = {
    "dnd5e": {"die": 20, "stat": "dex_mod", "label": "", "ties": "stat",
              "choose": False, "required": False},
    "pf2e":  {"die": 20, "stat": "perception", "label": "Perception",
              "ties": "foes_first", "choose": True, "required": True},
    "brp":   {"die": None, "stat": "dex", "label": "DEX", "ties": "none",
              "choose": False, "required": True},
    # The SRD's default is one roll per SIDE (1d8 + the side's best DEX mod);
    # its optional individual initiative is the per-combatant form this script
    # rolls. NPCs usually add nothing, so a missing dex_mod is 0.
    "cwn":   {"die": 8, "stat": "dex_mod", "label": "DEX", "ties": "pcs_first",
              "choose": False, "required": False},
}


class CombatError(Exception):
    """A request this system's rules cannot answer. Printed; exit 2."""


def _rules(system: str) -> dict:
    if system not in INITIATIVE:
        known = ", ".join(sorted(INITIATIVE))
        raise CombatError(
            f"no initiative rule for system '{system}' (known: {known}). Add a "
            f"row to INITIATIVE in scripts/combat.py, or pass --system dnd5e "
            f"to force d20 + DEX.")
    return INITIATIVE[system]


def _init_stat(c: dict, rules: dict) -> tuple:
    """Return (modifier or rank, label) for one combatant."""
    if rules["choose"] and "init_mod" in c:
        return int(c["init_mod"]), str(c.get("init_label") or "")
    if rules["required"] and rules["stat"] not in c:
        hint = ' (or "init_mod" to roll another statistic)' if rules["choose"] else ""
        raise CombatError(
            f"'{c.get('name', '?')}' has no \"{rules['stat']}\" — initiative in "
            f"this system uses {rules['label'] or rules['stat']}{hint}")
    return c.get(rules["stat"], 0), rules["label"]


def initiative_order(combatants: list[dict], system: str = "dnd5e", campaign: str = "") -> list[dict]:
    """Order combatants by the system's initiative rule, first to act first."""
    rules = _rules(system)
    for c in combatants:
        value, label = _init_stat(c, rules)
        if system == "dnd5e" and campaign:
            import tracker
            mods = tracker.active_modifiers(campaign, c["name"], "check", system)
            raw, disadvantage, total, details = _d20_with_modifiers(mods)
            c["initiative_roll"] = raw
            c["initiative"] = raw + value + total
            if mods:
                c["initiative_effects"] = details
                c["initiative_disadvantage"] = disadvantage
        elif rules["die"]:
            raw = _d(rules["die"])
            c["initiative_roll"] = raw
            c["initiative"] = raw + value
        else:
            c["initiative_roll"] = None
            c["initiative"] = value
        if label:
            c["initiative_label"] = label
        c.setdefault("conditions", [])
        c.setdefault("temp_hp", 0)

    ties = rules["ties"]
    if ties == "stat":
        key = lambda x: (x["initiative"], x.get(rules["stat"], 0))
    elif ties == "foes_first":
        key = lambda x: (x["initiative"], x.get("type") != "pc")
    elif ties == "pcs_first":
        key = lambda x: (x["initiative"], x.get("type") == "pc")
    else:
        key = lambda x: x["initiative"]
    # sorted() stays stable under reverse=True, so "none" keeps input order.
    return sorted(combatants, key=key, reverse=True)


def format_initiative_line(c: dict, system: str = "dnd5e") -> str:
    rules = _rules(system)
    label = c.get("initiative_label", "")
    if not rules["die"]:
        lead = f"{label} " if label else ""
        return f"  {c['name']}: {lead}{c['initiative']}"
    if "initiative_effects" in c:
        rolls = f"d20({c['initiative_roll']})" + (" with disadvantage" if c["initiative_disadvantage"] else "")
        effects = "".join(f" {m['label']}({m['total']:+d})" for m in c["initiative_effects"])
        return f"  {c['name']}: {rolls} + {c.get('dex_mod', 0)} DEX{effects} = {c['initiative']}"
    mod = c["initiative"] - c["initiative_roll"]
    if not label:
        # The pre-table D&D 5e line, unchanged.
        return f"  {c['name']}: d{rules['die']}({c['initiative_roll']}) + {mod} = {c['initiative']}"
    return f"  {c['name']}: d{rules['die']}({c['initiative_roll']}) + {mod} {label} = {c['initiative']}"


def print_tracker(combatants: list[dict], round_num: int = 1):
    print(f"\n{'='*68}")
    print(f"  COMBAT — Round {round_num}")
    print(f"{'='*68}")
    print(f"  {'#':<3} {'Name':<18} {'Init':>5} {'HP':>8} {'AC':>4}  Conditions")
    print(f"  {'-'*62}")
    for i, c in enumerate(combatants, 1):
        hp_str = f"{c['hp']}/{c.get('max_hp', c['hp'])}"
        cond = ", ".join(c.get("conditions", [])) or "—"
        marker = "► " if i == 1 else "  "
        print(f"  {marker}{i:<2} {c['name']:<18} {c['initiative']:>5} {hp_str:>8} {c.get('ac', '—'):>4}  {cond}")
    print(f"{'='*68}\n")


# ── Per-system attack resolution ──────────────────────────────────────────────

def _roll_mod(value: str, double_dice: bool = False) -> "tuple[int, list[int]]":
    """Roll a tracked modifier such as '+1d4', '-1d4' or '+2'."""
    m = re.match(r'^([+-]?)(?:(\d*)d(\d+)|(\d+))$', str(value).strip().lower())
    if not m:
        raise CombatError(f"bad modifier: {value!r}")
    sign = -1 if m.group(1) == "-" else 1
    if m.group(3):
        n = int(m.group(2) or 1) * (2 if double_dice else 1)
        rolls = [_d(int(m.group(3))) for _ in range(n)]
        return sign * sum(rolls), rolls
    return sign * int(m.group(4)), []


def _apply_attack_mods(attack_mods) -> "tuple[int, list[dict]]":
    mod_total = 0
    mod_rolls = []
    for label, value in attack_mods or []:
        v, rs = _roll_mod(value)
        mod_total += v
        mod_rolls.append({"label": label, "value": value, "rolls": rs, "total": v})
    return mod_total, mod_rolls


def _d20_with_modifiers(modifiers):
    raw = _d(20)
    disadvantage = any(value == "disadvantage" for _, value in modifiers or [])
    if disadvantage:
        raw = min(raw, _d(20))
    flat, details = _apply_attack_mods([(label, value) for label, value in modifiers or []
                                        if value != "disadvantage"])
    return raw, disadvantage, flat, details


def _apply_damage_mods(damage_mods, double_dice: bool = False) -> "tuple[int, list[int], list[dict]]":
    extra = 0
    rolls: list[int] = []
    details: list[dict] = []
    for label, value in damage_mods or []:
        v, rs = _roll_mod(value, double_dice=double_dice)
        extra += v
        rolls.extend(rs)
        details.append({"label": label, "value": value, "rolls": rs, "total": v})
    return extra, rolls, details


def resolve_attack(atk_bonus: int, target_ac: int, dmg_notation: str, is_crit: bool = False,
                   attack_mods: list | None = None, damage_mods: list | None = None) -> dict:
    """D&D 5e: a natural 20 always hits and crits, a natural 1 always misses."""
    raw, dis, mod_total, mod_rolls = _d20_with_modifiers(attack_mods)
    total_atk = raw + atk_bonus + mod_total
    hit = raw == 20 or (raw != 1 and total_atk >= target_ac)
    crit = raw == 20 or (is_crit and hit)

    result = {
        "d20": raw,
        "attack_bonus": atk_bonus,
        "total": total_atk,
        "target_ac": target_ac,
        "hit": hit,
        "crit": crit,
        "auto_crit": bool(is_crit and hit and raw != 20),
        "fumble": raw == 1,
        "disadvantage": dis,
    }
    if mod_rolls:
        result["attack_mods"] = mod_rolls

    if hit:
        dmg, rolls = dice(dmg_notation)
        if crit:
            extra, extra_rolls = dice(dmg_notation.split("+")[0].split("-")[0])
            dmg += extra
            rolls += extra_rolls
        d_extra, d_rolls, d_details = _apply_damage_mods(damage_mods, double_dice=crit)
        if d_details:
            dmg += d_extra
            rolls += d_rolls
            result["damage_mods"] = d_details
        result["damage"] = max(0, dmg)
        result["damage_rolls"] = rolls
        result["damage_notation"] = dmg_notation

    return result


def format_attack(r: dict) -> str:
    lines = []
    flag = ""
    if r["crit"]:
        flag = (" *** CRITICAL HIT (target helpless within 5 ft)! ***" if r.get("auto_crit")
                else " *** CRITICAL HIT! ***")
    elif r["fumble"]:
        flag = " *** FUMBLE — automatic miss ***"

    mods = "".join(f" + {m['label']} {m['value']}({m['total']:+d})" for m in r.get("attack_mods", []))
    atk_str = f"d20({r['d20']}) + {r['attack_bonus']}{mods} = {r['total']} vs AC {r['target_ac']}"
    if r.get("disadvantage"):
        atk_str += " (disadvantage)"
    outcome = "HIT" if r["hit"] else "MISS"
    lines.append(f"Attack: {atk_str} — {outcome}{flag}")

    if r.get("damage") is not None:
        note = " (crit: doubled dice)" if r["crit"] else ""
        dmods = "".join(f" + {m['label']} {m['value']}({m['total']:+d})" for m in r.get("damage_mods", []))
        lines.append(f"Damage: {r['damage_rolls']} + mod{dmods} = {r['damage']} {r['damage_notation'].split('+')[0].split('-')[0][1:]}dmg{note}")

    if r.get("mastery_text"):
        lines.append(f"Mastery: {r['mastery_text']}")

    return "\n".join(lines)


def resolve_attack_pf2e(atk_bonus: int, target_ac: int, dmg_notation: str,
                        is_crit: bool = False,
                        attack_mods: list | None = None,
                        damage_mods: list | None = None) -> dict:
    """PF2e Strike: four degrees of success against AC."""
    raw = _d(20)
    mod_total, mod_rolls = _apply_attack_mods(attack_mods)
    total = raw + atk_bonus + mod_total
    degree = pf2e_degree(raw, total, target_ac)
    if is_crit and degree == 2:
        degree = 3
    result = {
        "d20": raw,
        "attack_bonus": atk_bonus,
        "total": total,
        "target_ac": target_ac,
        "degree": degree,
        "hit": degree >= 2,
        "crit": degree == 3,
        "fumble": False,
    }
    if mod_rolls:
        result["attack_mods"] = mod_rolls
    if degree >= 2:
        dmg, rolls = dice(dmg_notation)
        d_extra, d_rolls, d_details = _apply_damage_mods(damage_mods, double_dice=False)
        if d_details:
            dmg += d_extra
            rolls += d_rolls
            result["damage_mods"] = d_details
        result["damage_rolled"] = max(0, dmg) if d_details else dmg
        result["damage"] = result["damage_rolled"] * 2 if degree == 3 else result["damage_rolled"]
        result["damage_rolls"] = rolls
        result["damage_notation"] = dmg_notation
    return result


def format_attack_pf2e(r: dict) -> str:
    shift = ""
    if r["d20"] == 20:
        shift = " (natural 20: one step better)"
    elif r["d20"] == 1:
        shift = " (natural 1: one step worse)"
    mods = "".join(f" + {m['label']} {m['value']}({m['total']:+d})" for m in r.get("attack_mods", []))
    lines = [f"Strike: d20({r['d20']}) + {r['attack_bonus']}{mods} = {r['total']} vs AC "
             f"{r['target_ac']} — {PF2E_DEGREES[r['degree']]}{shift}"]
    if r.get("damage") is not None:
        dmods = "".join(f" + {m['label']} {m['value']}({m['total']:+d})" for m in r.get("damage_mods", []))
        if r["crit"]:
            lines.append(f"Damage: {r['damage_rolls']} + mod{dmods} = {r['damage_rolled']} "
                         f"x2 = {r['damage']} (critical hit: double damage)")
        else:
            lines.append(f"Damage: {r['damage_rolls']} + mod{dmods} = {r['damage']}")
    return "\n".join(lines)


def parse_trauma(spec: str) -> tuple:
    """"1d8/x3" -> ("1d8", 3). The die may carry a bonus ("1d8+1/x3")."""
    m = re.match(r'^\s*(\d*d\d+(?:[+-]\d+)?)\s*/\s*x?(\d+)\s*$', str(spec).lower())
    if not m:
        raise CombatError(f"bad --trauma {spec!r}: expected <die>/x<rating>, e.g. 1d8/x3")
    return m.group(1), int(m.group(2))


def parse_shock(spec: str) -> tuple:
    """"2/13" -> (2, 13); "5/-" -> (5, None), Shock that applies at any AC."""
    m = re.match(r'^\s*(\d+)\s*/\s*(?:ac\s*)?(\d+|-|any)\s*$', str(spec).lower())
    if not m:
        raise CombatError(f"bad --shock {spec!r}: expected <points>/<ac>, e.g. 2/13 or 5/-")
    return int(m.group(1)), (None if m.group(2) in ("-", "any") else int(m.group(2)))


def resolve_attack_cwn(atk_bonus: int, target_ac: int, dmg_notation: str,
                       is_crit: bool = False, trauma: str = "", tt: int = 6,
                       shock: str = "",
                       attack_mods: list | None = None,
                       damage_mods: list | None = None) -> dict:
    """Cities Without Number: d20 + attack bonus against the target's Ranged
    or Melee AC, and nothing else decides the hit — no natural 20 or 1.
    """
    die, rating = parse_trauma(trauma) if trauma else ("", 0)
    if is_crit and not die:
        raise CombatError("--crit in cwn makes the hit a Traumatic Hit, which "
                          "needs the weapon's --trauma <die>/x<rating>")
    shock_pts, shock_ac = parse_shock(shock) if shock else (0, None)
    shock_applies = bool(shock) and (shock_ac is None or target_ac <= shock_ac)

    raw = _d(20)
    mod_total, mod_rolls = _apply_attack_mods(attack_mods)
    total = raw + atk_bonus + mod_total
    hit = total >= target_ac
    result = {
        "d20": raw,
        "attack_bonus": atk_bonus,
        "total": total,
        "target_ac": target_ac,
        "hit": hit,
        "crit": False,
        "fumble": False,
        "trauma_die": die,
        "trauma_target": tt,
        "shock": shock_pts if shock_applies else 0,
    }
    if mod_rolls:
        result["attack_mods"] = mod_rolls
    if hit:
        dmg, rolls = dice(dmg_notation)
        d_extra, d_rolls, d_details = _apply_damage_mods(damage_mods, double_dice=False)
        if d_details:
            dmg = max(0, dmg + d_extra)
            rolls += d_rolls
            result["damage_mods"] = d_details
        result["damage_rolled"] = dmg
        result["damage_rolls"] = rolls
        if die:
            t_roll, _ = dice(die)
            traumatic = is_crit or t_roll >= tt
            result.update(trauma_roll=t_roll, traumatic=traumatic, trauma_rating=rating)
            if traumatic:
                dmg *= rating
        if shock_applies and dmg < shock_pts:
            dmg = shock_pts
        result["damage"] = dmg
    elif shock_applies:
        result["damage"] = shock_pts
    return result


def format_attack_cwn(r: dict) -> str:
    mods = "".join(f" + {m['label']} {m['value']}({m['total']:+d})" for m in r.get("attack_mods", []))
    lines = [f"Attack: d20({r['d20']}) + {r['attack_bonus']}{mods} = {r['total']} vs AC "
             f"{r['target_ac']} — {'HIT' if r['hit'] else 'MISS'}"]
    if r["hit"]:
        dmods = "".join(f" + {m['label']} {m['value']}({m['total']:+d})" for m in r.get("damage_mods", []))
        lines.append(f"Damage: {r['damage_rolls']} + mod{dmods} = {r['damage_rolled']}")
        if r["trauma_die"]:
            if r["traumatic"]:
                why = "Execution Attack" if r["trauma_roll"] < r["trauma_target"] else "TRAUMATIC HIT"
                lines.append(f"Trauma: {r['trauma_die']}({r['trauma_roll']}) vs TT "
                             f"{r['trauma_target']} — {why} x{r['trauma_rating']} = "
                             f"{r['damage_rolled'] * r['trauma_rating']} damage")
            else:
                lines.append(f"Trauma: {r['trauma_die']}({r['trauma_roll']}) vs TT "
                             f"{r['trauma_target']} — not traumatic")
        else:
            lines.append("Trauma: roll the weapon's Trauma Die against the target's "
                         "Trauma Target (or pass --trauma <die>/x<rating> --tt N)")
        if r["shock"] and r["damage"] == r["shock"] and r["damage"] > r["damage_rolled"]:
            lines.append(f"Shock floor: a hit never deals less than its Shock — {r['damage']} damage")
    elif r["shock"]:
        lines.append(f"Shock: {r['shock']} damage on the miss")
    return "\n".join(lines)


# system -> (resolver, formatter). A system with no row has no d20-against-AC
# attack (BRP rolls a percentile skill against a defence), and `attack` says so
# rather than applying another system's arithmetic.
ATTACK_RESOLVERS = {
    "dnd5e": (resolve_attack, format_attack),
    "pf2e":  (resolve_attack_pf2e, format_attack_pf2e),
    "cwn":   (resolve_attack_cwn, format_attack_cwn),
}

# Options a system's resolver takes beyond the shared four. Passing one to a
# system that has no such rule is refused rather than ignored.
ATTACK_OPTIONS = {
    "dnd5e": ("attack_mods", "damage_mods"),
    "pf2e":  ("attack_mods", "damage_mods"),
    "cwn":   ("trauma", "tt", "shock", "attack_mods", "damage_mods"),
}


def attack(system: str, atk_bonus: int, target_ac: int, dmg_notation: str,
           is_crit: bool = False, mastery: str = "", ability_mod: int = 0,
           topple_dc: int | None = None, prof: int | None = None,
           target_con_save: int | None = None, ruleset: str = "2024",
           cleave_ac: int | None = None, cleave_used: bool = False, **options) -> str:
    if system not in ATTACK_RESOLVERS:
        known = ", ".join(sorted(ATTACK_RESOLVERS))
        raise CombatError(
            f"`attack` has no resolver for system '{system}' (known: {known}). "
            f"Resolve the attack as systems/{system}/system.md describes, "
            f"rolling with dice.py.")
    if mastery and (system != "dnd5e" or ruleset != "2024"):
        raise CombatError(f"Weapon mastery requires D&D 5e 2024 (selected: {system} {ruleset})")
    extra = sorted(set(options) - set(ATTACK_OPTIONS.get(system, ())))
    if extra:
        flags = ", ".join(f"--{k}" for k in extra)
        raise CombatError(f"{flags} has no meaning in system '{system}'")
    resolver, formatter = ATTACK_RESOLVERS[system]
    res = resolver(atk_bonus, target_ac, dmg_notation, is_crit, **options)
    if mastery and system == "dnd5e":
        m_out = apply_mastery(
            mastery, res["hit"], ability_mod=ability_mod,
            save_dc=topple_dc, prof=prof, target_save=target_con_save,
            d20_fn=lambda: _d(20), cleave_used=cleave_used,
        )
        res["mastery"] = m_out
        res["mastery_text"] = m_out["text"]
        if mastery.lower() == "cleave" and m_out["applies"] and cleave_ac is not None:
            # The first damage expression already includes the ability modifier.
            die, flat = re.fullmatch(r"(\d*d\d+)([+-]\d+)?", dmg_notation.strip().lower()).groups()
            second_damage = die + f"{int(flat or 0) - max(0, ability_mod):+d}"
            second = resolve_attack(atk_bonus, cleave_ac, second_damage, **options)
            return formatter(res) + "\nCleave (second target, used this turn):\n" + formatter(second)
    return formatter(res)


def _opt(args: list, flag: str):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None


def _int_opt(args: list, flag: str):
    v = _opt(args, flag)
    return int(v) if v is not None else None


def _split_system_flags(argv: list) -> tuple:
    """Extract shared campaign and edition options wherever they appear."""
    rest, campaign, system, ruleset = [], "", "", ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-c", "--campaign", "--system", "--ruleset", "--version") and i + 1 < len(argv):
            if a == "--system":
                system = argv[i + 1]
            elif a in ("--ruleset", "--version"):
                ruleset = argv[i + 1]
            else:
                campaign = argv[i + 1]
            i += 2
            continue
        rest.append(a)
        i += 1
    return rest, campaign, system, ruleset


def main(argv: list) -> int:
    argv, campaign, override, ruleset = _split_system_flags(argv)
    if len(argv) < 1:
        print(__doc__)
        return 1

    campaign = campaign or os.environ.get("CAMPAIGN", "")
    system = resolve_system(campaign, override)
    if not ruleset and campaign:
        from paths import campaign_system_version
        ruleset = campaign_system_version(campaign, "2014")
    ruleset = ruleset or "2014"
    cmd = argv[0]

    try:
        if cmd == "init":
            combatants = json.loads(argv[1])
            # Store max_hp
            for c in combatants:
                c["max_hp"] = c["hp"]
            ordered = initiative_order(combatants, system, campaign)
            print_tracker(ordered)
            print("Initiative rolls:" if _rules(system)["die"] else "Initiative order:")
            for c in ordered:
                print(format_initiative_line(c, system))
            print()
            print("STATE_JSON:", json.dumps(ordered))

        elif cmd == "tracker":
            state = json.loads(argv[1])
            round_num = int(argv[2]) if len(argv) > 2 else 1
            print_tracker(state, round_num)

        elif cmd == "attack":
            args = argv[1:]
            atk = int(args[args.index("--atk") + 1])
            ac = int(args[args.index("--ac") + 1])
            dmg = args[args.index("--dmg") + 1]
            crit = "--crit" in args
            options = {}
            for flag in ("--trauma", "--tt", "--shock"):
                if flag in args:
                    value = args[args.index(flag) + 1]
                    options[flag[2:]] = int(value) if flag == "--tt" else value
            if "--effects" in args:
                who = _opt(args, "--effects")
                camp = campaign or os.environ.get("CAMPAIGN", "")
                if not who or not camp:
                    print("combat.py: --effects needs -c <campaign> and entity name", file=sys.stderr)
                    return 2
                scripts_dir = str(pathlib.Path(__file__).resolve().parent)
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                import tracker
                options["attack_mods"] = tracker.active_modifiers(camp, who, "attack", system)
                options["damage_mods"] = tracker.active_modifiers(camp, who, "damage", system)
            if "--mastery" in args:
                options["mastery"] = _opt(args, "--mastery") or ""
                options["cleave_ac"] = _int_opt(args, "--cleave-ac")
                options["cleave_used"] = "--cleave-used" in args
                if "--ability-mod" in args:
                    options["ability_mod"] = _int_opt(args, "--ability-mod") or 0
                if "--topple-dc" in args:
                    options["topple_dc"] = _int_opt(args, "--topple-dc")
                if "--prof" in args:
                    options["prof"] = _int_opt(args, "--prof")
                if "--target-con-save" in args:
                    options["target_con_save"] = _int_opt(args, "--target-con-save")
            print(attack(system, atk, ac, dmg, crit, ruleset=ruleset, **options))

        elif cmd == "masteries":
            if system != "dnd5e" or ruleset != "2024":
                raise CombatError("Weapon mastery requires D&D 5e 2024")
            print(list_masteries())

        elif cmd == "mastery":
            if system != "dnd5e" or ruleset != "2024":
                raise CombatError("Weapon mastery requires D&D 5e 2024")
            args = argv[1:]
            if not args:
                print("Usage: combat.py mastery <property> [--hit] [--ability-mod N] "
                      "[--prof N] [--target-con-save N] [--topple-dc N]")
                return 1
            prop = args[0]
            hit = "--hit" in args
            ability_mod = _int_opt(args, "--ability-mod") or 0
            save_dc = _int_opt(args, "--topple-dc")
            out = apply_mastery(
                prop, hit=hit, ability_mod=ability_mod, save_dc=save_dc,
                prof=_int_opt(args, "--prof"),
                target_save=_int_opt(args, "--target-con-save"),
                cleave_used="--cleave-used" in args,
                d20_fn=lambda: _d(20),
            )
            print(json.dumps(out, indent=2))

        else:
            print(f"Unknown command: {cmd}")
            return 1
    except CombatError as e:
        print(f"combat.py: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
