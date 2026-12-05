# Scripts — Character

Read this file before: `/gm character new`, `/gm character level-up`, or any system-specific stat calculation.

**Plugin root:** `<plugin-root>`
*(For non-D&D campaigns such as `pf2e`, `brp`, or `cwn`, read `<plugin-root>/systems/<system>/system.md` alongside this doc.)*

---

After writing or importing a named PC sheet, synchronize it with the roster and campaign registry.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/name_registry.py sync --campaign "NAME"
```

## Ability Scores — `systems/dnd5e/ability-scores.py`

```bash

# Random roll (4d6 drop lowest, six times)
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/ability-scores.py roll

# Validate a point-buy array
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/ability-scores.py pointbuy \
    --check STR=15 DEX=10 CON=15 INT=8 WIS=11 CHA=12
```

---

## Character Stats — `systems/dnd5e/character.py`

```bash

# Calculate full stat block at character creation (--ruleset 2014|2024 or -c "NAME")
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/character.py calc \
    --class fighter --level 1 \
    STR=15 DEX=10 CON=15 INT=9 WIS=11 CHA=14 -c "NAME" \
    --proficient STR CON Athletics Intimidation

# Level up / Hit Dice / Long Rest
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/character.py levelup \
    --class fighter --from 1 --hp-roll 7 --con-mod 2 -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/character.py hitdie --die d10 --con-mod 2 --hp 12 --max-hp 20 --remaining 2 --count 1 -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/character.py rest long --level 3 --hd-remaining 1 --hp 12 --max-hp 28 -c "NAME"
```

---

## SRD Lookup — `systems/dnd5e/lookup.py`

```bash

# Prepare the selected campaign edition before lookup or character creation:
# python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/build_srd.py --ensure --campaign "NAME"

python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/lookup.py spell "fireball" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/lookup.py monster "goblin" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/lookup.py condition "frightened" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/lookup.py feature "sneak attack" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/lookup.py item "cloak of protection" -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/combat.py masteries -c "NAME"
```

---

## XP Awards — `systems/dnd5e/xp.py`

```bash

# Preview XP (no file writes)
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/xp.py calc --ruleset 2014 --level 3 --players 2 --difficulty hard --type combat
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/xp.py calc --campaign "NAME" --characters "Aldric,Vesper" \
    --monsters "goblin:1/4:3,orc:1/2:2"

# Award by difficulty in a 2014 campaign
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/xp.py award \
    --campaign "NAME" --characters "Aldric,Vesper" --difficulty hard --type combat
# Award by monster CR in either edition
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/xp.py award \
    --campaign "NAME" --characters "Aldric,Vesper" \
    --monsters "goblin:1/4:3,orc:1/2:2"
# Award for a noncombat encounter in a 2024 campaign
python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/xp.py award \
    --campaign "NAME" --characters "Aldric,Vesper" \
    --difficulty moderate --type noncombat
```

Award reads the campaign's D&D edition. For a preview use the same `--campaign` and `--characters`, or use `--ruleset`, `--level` and `--players` to plan a new game. Both editions split the monsters’ raw XP equally. The 2014 thresholds are `easy`, `medium`, `hard` and `deadly`. Monster count and party size adjust encounter difficulty. The 2024 rules use `low`, `moderate` and `high` party budgets without a multiplier. [2024 Basic Rules](https://www.dndbeyond.com/sources/dnd/br-2024/dms-toolbox)

Monster lists use `name:cr:count`. CR accepts fractions, decimal equivalents and integers. Count defaults to 1.
