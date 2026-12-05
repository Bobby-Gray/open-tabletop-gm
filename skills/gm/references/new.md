# Start a campaign

1. Ask which system the table wants. Read `systems/<id>/system.md` from the plugin root and `references/gm-core.md` from the skill directory. For D&D, offer 2014 (SRD 5.1) and 2024 (SRD 5.2).
2. Run `scripts/paths.py list` through the launcher. Offer to load any existing campaign of the same name. For a new name, use the path returned by `scripts/paths.py campaign-dir "NAME"`. Create its `characters/` directory and copy the state, world, NPC and session-log templates. Stamp the system module and version in `state.md`. For D&D, prepare the selected rules after writing those tags.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/build_srd.py --ensure --campaign "NAME"
   ```

3. Ask about party size, starting level, tone, setting, tech or magic and danger. For bounded choices use the native `ask_question`. Use local dice for random selections.
4. Populate `world.md` with the Three Truths, a five-stage threat, at least two factions and three to five quest seeds. Give the three starting NPCs at least two relationships each. Put their index entries in `npcs.md` and their full blocks in `npcs-full.md`. Check new names with `scripts/name_registry.py check "NAME"`.
5. In the player's current model, offer a three-act, six-beat dynamic arc or a sandbox. Store the choice in `state.md → ## Campaign Arc` with consequences, visible pressure and steering notes. Use Carbon only for the unexpected, campaign-changing player choices described in the main skill.
6. Offer character creation. On entering play, follow the load procedure in `references/session.md` to choose display and roll modes, bind this conversation and capture the opening state.
