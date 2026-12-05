# Scripts — Combat

Read this file before: `/gm combat start`, processing any combat turn, or applying conditions/death saves.

**Plugin root:** `<plugin-root>`

---

## Dice — `scripts/dice.py`

```bash

python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20+5
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py 2d6+3
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py 4d6kh3        # keep highest 3 of 4d6
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20 adv       # advantage
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20+3 dis     # disadvantage + modifier
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20 --silent  # integer only
```

Say what the d20 is for with `--vs check|save|attack|death`, and optionally `--dc N`
(the AC, for an attack). A natural 20 or 1 is labelled only where the campaign's
system gives it a meaning: in D&D 5e that is attack rolls only (a critical hit,
an automatic miss); in PF2e any check, as a one-step shift in the degree of
success, which `--dc` resolves to all four degrees; in Cities Without Number
saves only (a natural 20 always succeeds, a natural 1 always fails — attacks
have no natural rule). Without `--vs` nothing is labelled — a natural 20 on an
ability check is not a critical hit. The system comes from `-c "NAME"` (its
`**System Module:**`) or `--system <name>`. A multi-die roll resolves against
`--dc` too, which is how a 2d6 skill check is rolled.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20+6 --vs attack --dc 15 --effects "Aldric" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20+4 --vs save --dc 18 --system pf2e
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py 2d6+1 --dc 8                      # cwn skill check
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20 --vs save --dc 14 --system cwn
```
`--effects <actor>` applies active tracker modifiers matching the `--vs` roll type (`attack`, `check`, `save`, `death`) and active exhaustion penalties.

---

## Combat — `scripts/combat.py`

```bash

# Order the combatants and print the tracker
python3 -B "<plugin-root>/scripts/gm.py" scripts/combat.py init '[{"name":"Mira","dex_mod":2,"hp":12,"ac":15,"type":"pc"}]' -c "NAME"

# Reprint tracker from saved state
python3 -B "<plugin-root>/scripts/gm.py" scripts/combat.py tracker '[{"name":"Mira","initiative":15,"hp":12,"ac":15,"type":"pc"}]' 2

# Resolve a single attack (--crit: a hit is a critical hit; --effects: apply active tracker modifiers;
# --mastery: D&D 5e 2024 weapon mastery property)
python3 -B "<plugin-root>/scripts/gm.py" scripts/combat.py attack --atk 10 --ac 20 --dmg 2d6+5 --effects "Aldric" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/combat.py mastery topple --hit --ability-mod 4 --prof 3 --target-con-save 2 -c "NAME"
```

`init` outputs a `STATE_JSON:` line — store in `state.md → ## Active Combat` between turns.

**The rules follow the campaign's system.** `-c "NAME"` reads `**System Module:**`
from its `state.md`; `--system <name>` overrides it; with neither, the rules are
D&D 5e. Each system's initiative stat goes in the combatant JSON under its own key:

| System | Initiative | JSON key | Ties | `attack` |
|--------|------------|----------|------|----------|
| `dnd5e` | d20 + DEX modifier | `dex_mod` | higher DEX modifier first | natural 20 hits and crits (dice doubled), natural 1 misses |
| `pf2e` | d20 + Perception modifier | `perception` | foes before PCs | four degrees: beat AC by 10 to crit, natural 20/1 shift one step; a crit doubles all damage |
| `brp` | no roll — DEX rank, highest first | `dex` | listed order (GM's call) | not supported — resolve the percentile attack and defence per `systems/brp/system.md` |
| `cwn` | 1d8 + DEX modifier (individual initiative) | `dex_mod` (NPCs may omit it) | PCs before foes | d20 + bonus vs AC, no natural rule and no crit; `--trauma <die>/x<rating> --tt N` rolls the Trauma Die on a hit, `--shock <pts>/<ac>` applies Shock on a miss |

- **PF2e:** a scene can call for a different initiative skill for one combatant
  (Stealth for an ambusher, Deception for a bluff). Give that combatant
  `"init_mod": <modifier>, "init_label": "Stealth"` and it rolls that instead of
  Perception. Fold the multiple attack penalty (−5 / −10, or −4 / −8 agile)
  into `--atk` yourself.
- **BRP:** `ac` is optional in the JSON (the tracker shows `—`); armour reduces
  damage in this system rather than being a target number.
- **Cities Without Number:** the rules' default is one initiative roll per
  SIDE (1d8 + the side's best DEX modifier); `init` rolls the optional
  individual form. For side initiative roll `dice.py 1d8+<best mod>` once per
  side instead. Pass the target's Ranged or Melee AC to `--ac` as the attack
  requires. Without `--trauma`, a hit prints a reminder to roll the weapon's
  Trauma Die against the target's Trauma Target by hand. `--crit` makes a hit
  Traumatic (an Execution Attack) and needs `--trauma`; `--trauma`, `--tt` and
  `--shock` are refused for any other system.
- **Any other system:** `init` and `attack` refuse with a message rather than
  apply another system's arithmetic. Add a row to `INITIATIVE` (and, for a
  d20-against-AC system, `ATTACK_RESOLVERS`) in `scripts/combat.py`, or run
  with `--system dnd5e` to accept d20 + DEX deliberately.

---

## Tracker — `scripts/tracker.py`

```bash

# Timed effects (duration: 10r rounds, 60m minutes, 8h hours, indef)
# Optional --mod / --on attach structured roll modifiers read by dice.py/combat.py --effects
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" effect start "TARGET" "Bless" 1m conc --source "CASTER" --mod "+1d4" --on attack,save
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" effect start "NAME" "Effect" indef
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" effect end   "NAME" "Effect"
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" effect round 1         # when every actor has finished round 1
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" effect advance 30m     # in-game time passed outside the calendar
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" rest long             # advance rest durations without calendar

# Conditions
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" condition add    "NAME" Frightened
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" condition remove "NAME" Frightened
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" condition clear  "NAME"

# Concentration
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" concentrate "NAME" "Spell"
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" concentrate "NAME" break

# Death saves
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" saves "NAME" success
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" saves "NAME" failure
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" saves "NAME" stable
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" saves "NAME" reset

# Status / clear
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" status
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" clear        # end of encounter: conditions + round effects
python3 -B "<plugin-root>/scripts/gm.py" scripts/tracker.py -c "NAME" clear --all  # everything, death saves included
```

**When to run:** condition applied/removed; concentration begins/breaks; PC drops to 0 HP; each death save; end of encounter → `clear`.

**Durations use game time.** After everyone acts, run `effect round N` with the completed round number. A D&D round spends 6 seconds, a BRP round 12. Repeating the number safely resumes play. Once numbered rounds begin, legacy per-actor ticks leave durations alone until encounter cleanup. Sidebar turn changes and breaks at the table spend no campaign time. For exploration, `effect advance 10m` spends ten additional minutes. `calendar.py advance` and `calendar.py rest` already spend their elapsed time on effects. Record each interval once. At encounter end, `clear` resets the round count and retains minute/hour effects.

For each target of Bless or Bane, start the effect with the same `--source "CASTER"`. Omitting the source means the target is also the caster. Use `concentrate "CASTER" break` after a failed concentration save. Changing the caster's spell removes its old grants from all targets. `effect end "TARGET" "SPELL" --source "CASTER"` removes just that target's grant.

---

## Display updates during combat (from startup.md)

```bash

# Combat start — push turn order
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py \
  --turn-order '{"order":["Mira"],"current":"Mira","round":1}' \
  --turn-current "Mira" --turn-round 1

# Advance turn
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --turn-current "NEXT_NAME"

# New round
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --turn-current "NAME" --turn-round 2

# HP change
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --hp 9 12

# Combat ended
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --turn-clear
```
