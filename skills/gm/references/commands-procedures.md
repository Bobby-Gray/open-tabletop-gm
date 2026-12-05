# At-table commands and campaign administration

Use the launcher in `SKILL.md`. Replace its quoted path and the sample arguments with the actual values. Keep the player's main model for these operations.

## Oracle, pinned facts and arc

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py ask --campaign "NAME" --likelihood 50/50
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py event
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py scene
python3 -B "<plugin-root>/scripts/gm.py" scripts/oracle.py chaos adjust --campaign "NAME" --pc-won
```

`ask` reads the campaign's chaos factor. `event` rolls a focus and `scene` rolls an action and subject. Each supports `--seed N` for replay. Show chaos with `chaos --campaign "NAME"`, set it with `chaos set --value 5 --campaign "NAME"` and use `--pc-lost` after a setback.

- `/gm pin FACT`, `list` and `remove N` edit the standing canon in `state.md → ## Pinned Facts`. Keep it across saves.
- `/gm world` shows the world overview. `/gm quests` shows active quests and open threads.
- `/gm arc status|advance|revise|view|new` reads or updates the dynamic beats in state or the structured arc in `arc.md`. When the party pre-empts planned pressure, record the cost, secondary consequence or deferred outcome in the original session.

## Graph, NPCs and name registry

- `/gm graph init` runs `scripts/gm_graph.py init --campaign "NAME"`. It creates an empty graph and preserves a populated one. Propose nodes and edges from the campaign and confirm before adding them. `add-node`, `add-edge`, `close-edge`, `set-disposition`, `show`, `list` and `scene-context` operate on this graph. Use the tool's `--help` for a subcommand's arguments.
- `/gm graph sync` runs `scripts/gm_graph.py extract --campaign "NAME" --deterministic --apply` locally, including offline. To use Hydrogen or an explicitly configured `AGY_GM_EXTRACT_CMD`, replace `--deterministic` with `--llm`.
- To show relationships, run `scripts/gm_graph.py list --campaign "NAME" --mermaid`. Put its stdout in a fenced Mermaid block in an AGY Markdown Artifact. To reopen it next session, also keep that Markdown under the resolved campaign's `assets/` directory. Preserve Unicode labels.
- `/gm npc NAME` uses that NPC's entry in `npcs-full.md`. For a rename use `scripts/npc_rename.py --help` and its preview before applying the change.
- `/gm registry` uses `scripts/name_registry.py` with `check`, `add`, `sync`, `retire`, `rebuild`, `lookup`, `list` or `clashes`. Check full names before creating an NPC or PC. Register a spoken name with `--alias "小林"` on `add` or compare it with `check`. For unsegmented names, use the table's actual form of address. Show full-name and spoken-name clashes separately.

## Characters, combat and rest

Use `scripts/character.md` and the chosen system for `/gm character new|sheet|import`, `/gm characters` and `/gm level up`. Offer descriptive or step-by-step creation. Save the campaign sheet in the resolved campaign's `characters/`. After creation, import, or a sheet update, run the following command. It reads character names from the sheets and updates both the campaign registry and shared roster. Register spoken aliases with `add`. For a PC rename, preview `npc_rename.py` with `--type pc --dry-run`. Retiring a PC preserves the sheet under `characters/retired/` and keeps its roster copy active while another campaign still uses it.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/name_registry.py sync --campaign "NAME"
```

Combat starts with the active system's initiative procedure in `scripts/combat.md`. Store the resulting order in `state.md → ## Active Combat`. After all actors finish round N, run the tracker’s numbered `effect round N` once for the whole party. At encounter end sync sheets, clear the encounter, close the display turn order and apply earned XP.

## `/gm rest <short|long>`

First apply each eligible character's recovery under `systems/<system>/system.md`. A D&D PC needs at least 1 HP at the start of a long rest to receive its benefits. Then advance the calendar **once** with `scripts/calendar.py -c "NAME" rest long` (or `short`). For a 2014 D&D long rest, pass `--unfed "NAME"` for anyone missing food or water. Use `--ineligible "NAME"` when a character cannot recover. The calendar also settles timed effects and eligible conditions. If the campaign has no calendar, use `scripts/tracker.py -c "NAME" rest long` instead. Keep the resulting clock, sheets and sidebar in sync.

## Display, settings and installation

- `/gm display start|stop|status` uses the matching `scripts/gm_display_turn.py` subcommand. For LAN use `start --lan`, with optional `--tls`. The detailed registration, poll and send procedures are in `scripts/startup.md`.
- `/gm tutor on|off`, `/gm autorun on|off [N]`, and `/gm autosave on|off` update the corresponding setting in `state.md → ## Session Flags`. The full plugin's hooks checkpoint only bound game conversations.
- `/gm path` runs `scripts/path_config.py`; use `set "DIRECTORY"` to select it or `reset` to restore the default. Use `--project "DIRECTORY"` when targeting a project from outside it.
- `/gm update --check` runs `scripts/update_skill.py --check`. For a requested update, run `scripts/update_skill.py --yes` and report the loaded version after restarting the host.

## Illustrate

Resolve the current campaign with `scripts/paths.py campaign-dir "NAME"` and create its `assets/` directory. Write the visible scene or portrait brief to a new descriptive `*.prompt.md` there, using the table's language. Keep future revelations out of the brief. Invoke the host's available image-generation capability with this text. If it returns a real image, copy the returned file into the same campaign directory, using its actual extension. Reopen it to verify the file and present a copy through a host Artifact. Keep the campaign path in the session log for reopening after load. If generation is unavailable, refused or returns no image, show the saved brief and report that the image is pending.
