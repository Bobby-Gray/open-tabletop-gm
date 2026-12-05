# Start a campaign

1. Ask which system the table wants. Read `systems/<id>/system.md` from the plugin root and `references/gm-core.md` from the skill directory. For D&D, offer 2014 (SRD 5.1) and 2024 (SRD 5.2).
2. Run `scripts/paths.py list` through the launcher. Offer to load any existing campaign of the same name. For a new D&D campaign, run `--check core` and complete any setup in `references/setup.md`. Then ensure the selected rules are available, using `2014` or `2024`, before creating any campaign files.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" systems/dnd5e/build_srd.py --ensure --ruleset 2024
   ```

   Once the chosen system is ready, use the path returned by `scripts/paths.py campaign-dir "NAME"`. Create its `characters/` directory and copy the state, world, NPC and session-log templates. Stamp the system module and version in `state.md`.

3. Ask about party size, starting level, tone, setting, tech or magic and danger. For bounded choices use the native `ask_question`. Use local dice for random selections.
4. Before drafting the world, judge whether the opening requires reconciling several interdependent timelines, faction motives, secrets or branching outcomes. When those dependencies make the setup complex, consult Carbon once to organize them. For example, changing the heir alters an alliance, a murder motive and the possible succession. Judge the dependencies yourself. An ordinary setting or a table already hosted by Carbon is handled in the current session. Otherwise send a short factual brief through the launcher, using the actual host model ID (or `inherit` when unreported). Make this consultation directly under the host's existing approvals. Read its advice, resolve contradictions and offer open branches to the player. On denial, timeout or unavailable advice, continue setup locally that turn. A restarted setup reuses its recorded result.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/model_routing.py --worldbuilding --campaign "NAME" --host-model "HOST_MODEL" --brief "SETTING FACTS AND LINKS"
   ```

5. Populate `world.md` with the Three Truths, a five-stage threat, at least two factions and three to five quest seeds. Give the three starting NPCs at least two relationships each. Put their index entries in `npcs.md` and their full blocks in `npcs-full.md`. Check new names with `scripts/name_registry.py check "NAME"`.

   Offer a three-act, six-beat dynamic arc or a sandbox. Store the player's choice in `state.md → ## Campaign Arc` with consequences, visible pressure and steering notes.
6. Offer character creation. After writing the named sheets and NPC index, sync the cast and the shared roster.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/name_registry.py sync --campaign "NAME"
   ```

   On entering play, follow the load procedure in `references/session.md` to choose display and roll modes, bind this conversation and capture the opening state.
