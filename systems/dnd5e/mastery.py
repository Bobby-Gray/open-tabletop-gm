"""
mastery.py — D&D 5e (2024 ruleset) Weapon Mastery properties.

Source: D&D 2024 SRD 5.2 Weapon-Mastery-Properties (CC-BY-4.0).
Used by `scripts/combat.py` when running attacks under `--system dnd5e`
(or campaigns with `**System Module:** dnd5e`).
"""
from __future__ import annotations

import secrets

MASTERY_PROPERTIES = {
    "cleave": (
        "Once per turn, after a melee hit, make a separate melee attack roll "
        "with the weapon against another creature within 5 ft of the first "
        "and within your reach. On the second hit add the ability modifier "
        "to damage only if it is negative."
    ),
    "graze": (
        "On miss, the target still takes damage equal to the ability "
        "modifier you used for the attack."
    ),
    "nick": (
        "Light-weapon extra attack costs no Bonus Action this turn "
        "(the second attack is part of the same Attack action)."
    ),
    "push": (
        "On hit, the target (Large or smaller) is pushed up to 10 ft "
        "directly away from you."
    ),
    "sap": (
        "On hit, the target has Disadvantage on its next attack roll "
        "before the start of your next turn."
    ),
    "slow": (
        "On hit, the target's Speed is reduced by 10 ft until the "
        "start of your next turn."
    ),
    "topple": (
        "On hit, target makes a CON save (DC 8 + the attacker's "
        "ability mod + proficiency) or is knocked Prone."
    ),
    "vex": (
        "On hit, you have Advantage on your next attack roll against "
        "this target before the end of your next turn."
    ),
}


def apply_mastery(
    property_name: str,
    hit: bool,
    ability_mod: int = 0,
    save_dc: int | None = None,
    prof: int | None = None,
    target_save: int | None = None,
    d20_fn=None,
    cleave_used: bool = False,
) -> dict:
    """Return text + structured outcome for a D&D 2024 weapon mastery property."""
    prop = property_name.lower()
    if prop not in MASTERY_PROPERTIES:
        return {
            "property": prop,
            "text": f"Unknown mastery: {property_name}",
            "applies": False,
        }

    description = MASTERY_PROPERTIES[prop]
    out: dict = {"property": prop, "description": description, "applies": False}
    if prop == "cleave" and hit:
        out.update(applies=not cleave_used, damage_ability_modifier=min(0, ability_mod),
                   text="Cleave already used this turn." if cleave_used else description)
        return out

    if prop == "graze":
        if hit:
            out["text"] = "(graze does not apply on hits — full damage rolled)"
            return out
        dmg = max(0, ability_mod)
        out["applies"] = True
        out["text"] = f"Graze — target still takes {dmg} damage (ability mod)"
        out["graze_damage"] = dmg
        return out

    if prop == "nick":
        out["applies"] = True
        out["text"] = (
            "Nick — the Light-weapon extra attack uses no Bonus Action this turn"
        )
        return out

    if not hit:
        out["text"] = f"({prop} requires a hit — attack missed; no effect)"
        return out

    out["applies"] = True

    if prop == "topple":
        if save_dc is not None:
            dc = save_dc
        elif prof is not None:
            dc = 8 + ability_mod + prof
        else:
            out["text"] = (
                f"Topple — target makes a CON save vs DC 8 + proficiency "
                f"{ability_mod:+d} or is knocked Prone (pass --prof to compute the DC)"
            )
            return out
        out["save_dc"] = dc
        if target_save is None:
            out["text"] = (
                f"Topple — target makes a CON save vs DC {dc} or is knocked "
                f"Prone (roll it with the target's CON save bonus)"
            )
            return out
        roll_d20 = d20_fn or (lambda: secrets.randbelow(20) + 1)
        save_roll = roll_d20()
        save_total = save_roll + target_save
        passed = save_total >= dc
        out["save_roll"] = save_roll
        out["save_bonus"] = target_save
        out["save_total"] = save_total
        out["save_passed"] = passed
        out["text"] = (
            f"Topple — target rolls CON save vs DC {dc}: "
            f"d20({save_roll}) {target_save:+d} = {save_total} "
            f"→ {'saved' if passed else 'PRONE'}"
        )
        return out

    tracker_hints = {
        "cleave": None,
        "push": None,
        "sap": "tracker: target → disadvantage on next attack (1 round)",
        "slow": "tracker: target speed -10 ft until start of attacker's next turn",
        "vex": "tracker: attacker → advantage on next attack vs this target (1 round)",
    }
    out["text"] = f"{prop.capitalize()} — {description}"
    if tracker_hints.get(prop):
        out["tracker_hint"] = tracker_hints[prop]
    return out


def list_masteries() -> str:
    """Print the full D&D 2024 weapon mastery property table."""
    lines = ["D&D 2024 Weapon Mastery Properties:", ""]
    for k in sorted(MASTERY_PROPERTIES):
        lines.append(f"  {k.capitalize():9s} {MASTERY_PROPERTIES[k]}")
    lines.append("")
    lines.append("Usage in combat:")
    lines.append("  python3 combat.py attack --atk N --ac N --dmg DICE --mastery <property>")
    lines.append(
        "  python3 combat.py attack ... --mastery topple --ability-mod 3 --prof 2 "
        "--target-con-save 1"
    )
    lines.append("  python3 combat.py attack ... --mastery graze --ability-mod 4")
    return "\n".join(lines)
