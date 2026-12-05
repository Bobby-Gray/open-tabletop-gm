# Scripts — General

Read for detailed calendar, search and dice options. Basic rolls use the command in the main skill.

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

Say what the d20 is for with `--vs check|save|attack|death`, optionally `--dc N` and `--effects <actor>` to apply active tracker modifiers. A natural 20 or 1 is labelled only where the campaign's
system gives it a meaning: in D&D 5e that is attack rolls only (a critical hit,
an automatic miss); in PF2e any check, as a one-step shift in the degree of
success, which `--dc` resolves to all four degrees. Without `--vs` nothing is
labelled — a natural 20 on an ability check is not a critical hit. The system
comes from `-c "NAME"` (its `**System Module:**`) or `--system <name>`.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20+6 --vs attack --dc 15 -c "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/dice.py d20+4 --vs save --dc 18 --system pf2e
```

---

## Calendar — `scripts/calendar.py`

```bash

# One-time setup (run during /gm new)
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" init \
    --date "15 Harvestmoon 1247" \
    --time "morning" \
    --months "Frostfall,Deepwinter,Thawmonth,Seedtime,Bloomtide,Highsun,Harvestmoon,Duskfall" \
    --month-length 30 \
    --day-names "Sunday,Moonday,Ironday,Windday,Earthday,Fireday,Starday"

# Time advancement
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" advance 8 hours
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" advance 2 days
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" rest short   # +1 hour
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" rest long    # +8 hours

# Query / manual set
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" now
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" set "22 Harvestmoon 1247" evening
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" time night
python3 -B "<plugin-root>/scripts/gm.py" scripts/calendar.py -c "NAME" events
```

**When to run:** after every rest; after significant travel or time skip; keep in sync with `state.md` in-world date.

---

## Campaign Search — `scripts/campaign_search.py`

Search campaign files before loading them in full. Use this first when a player asks about a past event, NPC, or location.

```bash

# Search all default files (state, log, archive, world, npcs)
python3 -B "<plugin-root>/scripts/gm.py" scripts/campaign_search.py -c "NAME" Lasswater

# Narrow to specific files
python3 -B "<plugin-root>/scripts/gm.py" scripts/campaign_search.py -c "NAME" "Vael letter" --files log,archive

# Multi-keyword AND search
python3 -B "<plugin-root>/scripts/gm.py" scripts/campaign_search.py -c "NAME" Vareth Kel

# More context around matches
python3 -B "<plugin-root>/scripts/gm.py" scripts/campaign_search.py -c "NAME" Harwick -C 6
```

File keys: `state` `log` `archive` `world` `seeds` `npcs` `npcsfull`
Default: state, log, archive, world, npcs

---

## Recap, Oracle, Corpus Check & Name Registry

```bash

# Read the last completed recap. This command can be repeated during play.
python3 -B "<plugin-root>/scripts/gm.py" scripts/session_recap.py diff     --campaign "NAME" --json

# Rollable Mythic / Ironsworn / One Page Solo oracles
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py chaos   --campaign "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py chaos adjust --campaign "NAME" --pc-won
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py ask     --likelihood 50/50 --campaign "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py event
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py scene

# Lazy-corpus layout validation after /gm import
python3 -B "<plugin-root>/scripts/gm.py" scripts/corpus_check.py --campaign "NAME"

# Cross-campaign name registry & PC first-name clash detection
python3 -B "<plugin-root>/scripts/gm.py" scripts/name_registry.py check   "Willa Torne"
python3 -B "<plugin-root>/scripts/gm.py" scripts/name_registry.py clashes --campaign "NAME"
python3 -B "<plugin-root>/scripts/gm.py" scripts/name_registry.py rebuild
```
