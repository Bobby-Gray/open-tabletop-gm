# Load, save and end a session

Replace the quoted plugin root and example arguments with their actual values. Keep each launcher invocation a separate host command.

## Load

1. If no name was supplied, run the first command and offer the valid campaigns with their sources. For a duplicate, ask which listed source the player wants. For every launcher call in this session, put `--data-root "CHOSEN_DATA_ROOT"` immediately after `gm.py` to select that source. Use the selected path for the whole session.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/paths.py list
   python3 -B "<plugin-root>/scripts/gm.py" scripts/migrate_system_version.py "NAME" --check
   ```

   Exit 0 means the system version is present. For exit 1 ask the table to choose a version, then run `scripts/migrate_system_version.py "NAME" --version 2014 --yes` with the selected value. On exit 2 report the missing state.
2. Read `references/gm-core.md`, the active system, `state.md`, `world.md`, the NPC index and the active character sheets. For an imported campaign follow the current chapter pointer as play reaches it. Keep future chapters and the full log out of the opening context. Read `references/companions.md` for active companions.
3. Ask for display mode (off, local, LAN, LAN with autorun) and dice mode (players or auto). Bind this game to the actual conversation ID supplied by the host or SessionStart hook. If the host omits it, manual play and saves are available. For a global game, include the hook workspace with `--workspace "WORKSPACE"` when binding and unbinding. Never substitute a workspace-wide ID. Read the last completed recap, then record the new opening snapshot. Repeating load in this session preserves the opening state.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/autosave_checkpoint.py --bind "NAME" --session-id "CONVERSATION_ID"
   python3 -B "<plugin-root>/scripts/gm.py" scripts/session_recap.py diff --campaign "NAME"
   python3 -B "<plugin-root>/scripts/gm.py" scripts/session_recap.py begin --campaign "NAME"
   ```

4. For display mode, read `scripts/startup.md` and register this campaign before pushing sidebar stats. If a graph exists, fetch local context with `scripts/gm_graph.py scene-context --campaign "NAME" --place "LOCATION" --present "NPC_IDS"`. Offer graph initialization on older saves. Give a short recap using the last completed changes and resume from the current decision.

## Save

1. Check sheets for previously applied damage, items and XP. Write character changes, current situation, clock, quests, factions, NPCs and recent events. Preserve pinned facts. Summarize older events in the continuity archive and append the session entry once. Update the structured chapter pointer or dynamic beats where play advanced.
2. Extract and persist relationships from the latest log entry.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_graph.py extract --campaign "NAME" --last-session-only --deterministic --apply
   ```

   Report which files were saved. If the graph step fails, retain the turn and written files, report the diagnostic, and retry this command after resolving it. Never reapply the turn's damage or awards on a graph retry.

## End, abandon and recap

- **End** completes the save, updates the session count once, and records the delta with `scripts/session_recap.py end --campaign "NAME"`. Request a reflection from each previously spawned companion and write its journal. Verify the display tail if active. Then run the unbind command below.
- **Abandon** asks the player to confirm discarding unsaved turns. On confirmation release the session binding and run `scripts/session_recap.py discard --campaign "NAME"` to remove its unfinished opening snapshot. The last completed recap stays available.
- **Recap** uses `scripts/session_recap.py diff --campaign "NAME"` and the latest log entry. The same completed session can be viewed again without changing its snapshots.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/autosave_checkpoint.py --unbind --session-id "CONVERSATION_ID"
```
