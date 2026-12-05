# Start or switch the display

Read this procedure for display play. In every command replace the quoted plugin root with its actual absolute path, including any spaces. Replace the sample campaign, conversation, and batch IDs with the values for this game. Give each command to the host separately. When the user grants a prefix approval, scope it to the specific script and subcommand.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py start
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py status
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py register "NAME"
```

Use `start --lan` for phones and add `--tls` for HTTPS. Open the address reported by this instance. Registration switches campaign and restores its saved tail. Repeat registration on reconnect, then push the complete sidebar below. Use the actual values from the selected sheets.

```bash
# Full party stats (--replace-players clears stale characters)
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --replace-players --json '{
  "players": [{
    "name": "Mira", "race": "Human", "class": "Fighter", "level": 1,
    "hp": {"current": 9, "max": 12, "temp": 0},
    "ac": 15, "initiative": "+2", "speed": 30,
    "hit_dice": {"remaining": 1, "max": 1, "die": "d10"},
    "ability_scores": {
      "str": {"score": 12, "mod": "+1"}, "dex": {"score": 12, "mod": "+1"},
      "con": {"score": 12, "mod": "+1"}, "int": {"score": 12, "mod": "+1"},
      "wis": {"score": 12, "mod": "+1"}, "cha": {"score": 12, "mod": "+1"}
    }
  }]
}'

# Spell slots (spellcasters only)
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME \
  --spell-slots '{"1":{"used":0,"max":4},"2":{"used":0,"max":3}}'

# Factions (use [] if none)
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py \
  --factions '[{"name":"FACTION","standing":"Allied"}]'

# Quests (use [] if none). Status: active | threat | resolved | failed
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py \
  --quests '[{"name":"QUEST","status":"active"}]'

# World time
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --world-time \
  '{"date":"DAY MONTH YEAR","day_name":"DAY","time":"morning","season":"SEASON","weather":"calm"}'

# If combat was active in state.md, restore turn order
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py \
  --turn-order '{"order":["Mira"],"current":"Mira","round":1}' \
  --turn-current "Mira" --turn-round 1
```

**Mid-session stat updates (partial — use whenever values change):**
```bash
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --hp 98 134
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --temp-hp 8      # 0 to clear
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --hit-dice-use
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --hit-dice-restore 2
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --conditions-add "Frightened"
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --conditions-remove "Frightened"
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --conditions ""   # clear all
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --concentrate "Bless"
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --concentrate ""  # clear
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --slot-use 3
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --slot-restore 3
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --inventory-add "Iron key"
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --player NAME --inventory-remove "Potion"
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --factions '[]'   # full replace
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --quests '[]'     # full replace; [] to clear
```

---

## Player turns

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py poll --json --consumer "CONVERSATION_ID"
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py send --player "小林:我查看桌子。" --npc '船长:他说“等一等”。'
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py ack "BATCH_ID" --consumer "CONVERSATION_ID"
```

Use one stable consumer per GM conversation. A retry returns the same pending batch to that consumer. Record its ID with the resolved turn before acknowledging it. If a retry finds this ID already resolved, acknowledge it without repeating its effects. To hand an unprocessed batch to another GM, use `scripts/gm_display_turn.py release "BATCH_ID" --consumer "CONVERSATION_ID"` before the new consumer polls. In autorun mode append `--wait` to poll and let the host wake the session. Send ordered blocks and stat changes in a single call, or use `send --batch-file "FILE"`. Use a host argument array when available so quoted dialogue remains one argument.

## Stop

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py stop
```
