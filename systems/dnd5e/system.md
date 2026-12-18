# System Module — D&D 5e

This file is loaded alongside `SKILL.md` at session start. It defines the mechanical rules, character structure, and dice conventions for D&D 5th Edition. Everything here is specific to 5e — generic GM principles are in `SKILL.md`.

---

## System Versions

Two ruleset versions are supported. The campaign's chosen version is recorded on the `state.md` header line as `**System Version:** <value>` and read by `paths.campaign_system_version()`.

| Value | Description | Default? |
|-------|-------------|----------|
| `2014` | Classic 5e (Player's Handbook 2014, original SRD). | yes |
| `2024` | 2024 revision (weapon mastery, expanded class features). |  |

`2014` is the default for legacy campaigns predating the field. The migrator script (`scripts/migrate_system_version.py`) stamps `2014` into pre-field campaigns when invoked at `/gm load`.

Per-version data files (when built) live under `systems/dnd5e/data/`:
- `dnd5e_srd.json` — 2014 dataset
- `dnd5e_srd_2024.json` — 2024 dataset (build via `build_srd.py --version 2024`; see `lookup.py --version`)

System-version-aware scripts (`lookup.py`, `build_srd.py`, etc.) accept a `--campaign <name>` flag (resolves the version from state.md) or an explicit `--version <value>` override. When neither is given, they fall back to `2014`.

---

## Dice Convention

- Most checks, attacks, and saves: `d20 + ability modifier + proficiency bonus (if applicable)` vs a Difficulty Class (DC) or Armor Class (AC)
- Damage: dice expression defined per weapon/spell (e.g. `1d8+3 slashing`)
- Advantage: roll `d20` twice, take higher — `dice.py d20 adv`
- Disadvantage: roll `d20` twice, take lower — `dice.py d20 dis`
- Critical hit on natural 20: double all damage dice

Example inline combat narration:
`Goblin attacks Aldric: d20+4 = 17 vs AC 16 — hit! 1d6+2 = 5 piercing damage`

---

## Ability Scores

Six scores: **STR, DEX, CON, INT, WIS, CHA**

Modifier = `floor((score - 10) / 2)`. Ranges: score 1 = −5, score 10/11 = +0, score 20 = +5.

Proficiency bonus by level: +2 (1–4), +3 (5–8), +4 (9–12), +5 (13–16), +6 (17–20).

**Generation scripts:**
```bash
python3 systems/dnd5e/ability-scores.py roll                       # 3 arrays of 4d6kh3
python3 systems/dnd5e/ability-scores.py pointbuy                   # show 27-point cost table
python3 systems/dnd5e/ability-scores.py pointbuy --check STR=15 DEX=10 CON=14 INT=8 WIS=12 CHA=13
python3 systems/dnd5e/ability-scores.py modifiers STR=15 DEX=10 CON=14 INT=8 WIS=12 CHA=13
```

---

## Character Structure

Key fields on every character sheet:

| Field | Notes |
|-------|-------|
| Race / Class / Level | Class determines hit die, features, spell progression |
| HP / Max HP / Temp HP | Hit die = class die (d6–d12) + CON mod per level |
| AC | Armor + DEX mod (if applicable) + shield + magic |
| Proficiency Bonus | See table above |
| Saving Throws | Proficiency in two saves per class |
| Spell Slots | Levels 1–9; used and max tracked per level |
| Hit Dice | Remaining / max; spent on short rest for HP recovery |
| Second Wind | Fighter feature; tracked boolean |
| Death Saves | 3 successes = stable; 3 failures = dead |
| Conditions | See conditions list below |
| Concentration | One sustained spell at a time |
| Inventory | Items, currency, attunement slots |
| XP | Current / threshold for next level |

**Character scripts:**

Pass `--race` (and `--subrace`, where the race has one) and the script applies
the racial ability bonuses itself, printing base / race / final. **Do not add
them by hand before calling it.** The scores you pass are the BASE array; an
unknown race exits non-zero rather than applying nothing, so a typo cannot
produce a sheet that is quietly missing its bonuses.

```bash
python3 systems/dnd5e/character.py calc --class fighter --level 1 \
    STR=15 DEX=10 CON=14 INT=9 WIS=11 CHA=13 \
    --proficient STR CON Athletics Intimidation

python3 systems/dnd5e/character.py calc --class cleric --level 1 \
    --race dwarf --subrace hill-dwarf \
    STR=15 DEX=10 CON=14 INT=9 WIS=13 CHA=11

python3 systems/dnd5e/character.py levelup --class fighter --from 1 --hp-roll 7 --con-mod 2 --hp 9 --max-hp 12
python3 systems/dnd5e/character.py xp --level 1 --gained 150
```

---

## XP Thresholds

| Level | XP | Level | XP |
|-------|----|-------|----|
| 2 | 300 | 11 | 85,000 |
| 3 | 900 | 12 | 100,000 |
| 4 | 2,700 | 13 | 120,000 |
| 5 | 6,500 | 14 | 140,000 |
| 6 | 14,000 | 15 | 165,000 |
| 7 | 23,000 | 16 | 195,000 |
| 8 | 34,000 | 17 | 225,000 |
| 9 | 48,000 | 18 | 265,000 |
| 10 | 64,000 | 19 | 305,000 |
|    |        | 20 | 355,000 |

---

## Rests

**Short rest (1 hour):** Spend any number of Hit Dice; roll each + CON mod → recover that much HP. Second Wind and some class features recharge. Advance time: `calendar.py rest short` (timed effects count the hour down; conditions and concentration are not cleared).

**Long rest (8 hours):** A character must have **at least 1 HP** to gain a long rest's benefits — one at 0 HP regains nothing until they are healed or stabilise and recover. Otherwise:
- Regain all lost HP.
- Regain spent Hit Dice: **2014** — up to half the character's total, rounded down, minimum 1; **2024** — all of them. Read `**System Version:**` in state.md.
- Regain all spell slots and most features.
- Reduce **exhaustion by 1** (2014: only if the character has had food and water).
- **Concentration ends** — sleep breaks it. `calendar.py rest long` ends it in the tracker.
- **Lasting conditions stay.** A curse, a disease, a poison with its own duration, petrification — a rest does not cure them, and a character's death-save tally is cleared by regaining HP, not by sleeping. Do **not** run `tracker.py clear` or `clear --all` for a rest.

Advance time: `calendar.py rest long` — it also counts the eight hours down on timed effects, so a one-hour spell cast before the rest has expired when the party wakes.

---

## Reactions

Each character has one reaction per round. A reaction a player readies sits on the `Readied:` line under `## Active Combat` and is applied before the hit or spell it changes (SKILL.md, *A reaction comes before the result it changes*). Spell save DC is 8 + proficiency bonus + spellcasting modifier.

| Reaction | Trigger | Effect |
|---|---|---|
| Shield (1st-level slot) | Hit by an attack | AC +5 until the start of their next turn: a total from AC to AC+4 that isn't a natural 20 misses, and so does every later attack this round under the raised AC |
| Counterspell (3rd-level slot or higher) | A creature within 60 ft casts a spell | 2014: a spell of the slot's level or lower fails; a higher one fails only on the caster's check, d20 + spellcasting modifier vs DC 10 + the spell's level. 2024: the caster makes a CON save against the spell save DC; on a fail the spell does nothing and the caster keeps its slot |
| Hellish Rebuke (1st-level slot) | Damaged by a creature it can see | That creature makes a DEX save against the spell save DC: 2d10 fire, +1d10 per slot level above 1st, half on a save |
| Uncanny Dodge (Rogue) | Hit by an attacker it can see | The attack's damage is halved |
| Deflect Missiles (2014, Monk) / Deflect Attacks (2024) | Hit by a ranged weapon attack (2014) / an attack (2024) | Damage reduced by 1d10 + DEX modifier + Monk level |
| Feather Fall (1st-level slot) / Slow Fall (Monk) | Falling | Feather Fall: up to five falling creatures drop 60 ft a round and take no falling damage. Slow Fall: 5 × Monk level less falling damage |

---

## Death Saves

At 0 HP a PC is unconscious and must roll death saves at the start of each turn (`d20`, no modifiers):
- **10+:** success (3 = stable)
- **9 or lower:** failure (3 = dead)
- **Natural 20:** regain 1 HP, regain consciousness
- **Natural 1:** counts as 2 failures

Track via `tracker.py saves <name> success/failure/stable/reset`

---

## Conditions

| Condition | Severity |
|-----------|----------|
| Unconscious, Paralyzed, Petrified, Stunned | Critical (red) |
| Incapacitated, Frightened, Poisoned, Charmed, Exhausted | Warning (amber) |
| Grappled, Restrained, Prone, Blinded, Deafened | Info (blue) |
| Invisible | Buff (green) |

Apply via `tracker.py condition add <name> <condition>` or `send.py --stat-condition-add`.

---

## Inspiration

Award Inspiration immediately when a player makes a bold roleplay choice, acts on their character's flaws/bonds, or does something that elevates the scene. Say why, then move on. A character can hold only one Inspiration — they lose it if they haven't used it when the next one would be awarded.

---

## SRD Data Lookup

The bundled dataset covers 1,467 records: spells, equipment, magic items, conditions, monsters, races, subraces, class features.

```bash
python3 systems/dnd5e/lookup.py spell "fireball"
python3 systems/dnd5e/lookup.py race "dwarf"            # incl. ability_bonuses
python3 systems/dnd5e/lookup.py subrace "hill dwarf"    # bonuses STACK on the race's
python3 systems/dnd5e/lookup.py item "cloak of protection"
python3 systems/dnd5e/lookup.py feature "sneak attack"
python3 systems/dnd5e/lookup.py condition "poisoned"
python3 systems/dnd5e/lookup.py monster "goblin"
python3 systems/dnd5e/lookup.py monster "dragon" --all
```

Sync dataset from upstream sources when needed:
```bash
python3 systems/dnd5e/sync_srd.py           # rebuild if upstream has new commits
python3 systems/dnd5e/sync_srd.py --force   # always rebuild
python3 systems/dnd5e/build_srd.py --status # show current dataset metadata
```

---

## Bold Play Reward

Award **Inspiration** — `push_stats.py --player <name> --inspiration true` if tracking on display.

**Hard mechanical trigger (the table-visible backstop for SKILL.md Standard 12).** Alongside the judgment calls, keep one automatic reward so bold play never goes unrewarded because the GM forgot: when a player character rolls a **natural 20** on any d20 test — or a natural 20 to stabilize on a death save — award that character Inspiration on the spot, unless they already hold it (Inspiration does not stack). The natural 20 is a moment everyone at the table sees, which is exactly what makes it a reliable anchor for the reward. Name it in a single beat and move on.
