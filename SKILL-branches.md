# GM Skill — Branch Router

This file is always in context. When any command or state transition occurs, look up the branch below. It tells you exactly which script file to read (if any) and what the terminal action is. Do not proceed to the terminal action until all listed steps are complete.

---

## `/gm load <name>`

**Minimal questions. Seven steps. Do them in order and stop.**

**Step 1 — Check display state:**
```
bash -c 'f=<skill-base>/display/app.pid; test -f "$f" && kill -0 $(cat "$f") 2>/dev/null && echo ON || echo OFF'
```
Store result as `display=ON` or `display=OFF`. Do not run `start-display.sh`.

**Step 2 — If `display=ON`, sync campaign and replay previous session tail:**

Skip this step entirely if `display=OFF`.

1. Register the active campaign (writes `.campaign` and reloads the per-campaign tail buffer):
   ```
   python3 <skill-base>/display/send.py --set-campaign <name> < /dev/null
   ```
2. Read `~/open-tabletop-gm/campaigns/<name>/session_tail.json`. **The campaign-side path is the authoritative one — do NOT read** the legacy/fallback at `<skill-base>/display/session_tail.json`; that file may exist from older sessions or other campaigns and will mislead the replay. If the campaign-side file does not exist, skip the rest of this step (display starts blank).
3. For each entry in the tail array, send it via `send.py` using the entry's keys:
   - `player` key present → `send.py --player <name>` with text via stdin
   - `npc` key present → `send.py --npc <name>` with text via stdin
   - `dice` key present → `send.py --dice` with text via stdin
   - `tutor` key present → `send.py --tutor` with text via stdin
   - `action` key present → `send.py --action <name>` with text via stdin
   - none of the above → `send.py` with text via stdin (plain narration)

   Send entries in array order. The display will render them as the previous session's last exchanges, restoring continuity for any reconnecting browser.

**Step 3 — System-version migration check** (legacy-campaign backwards compat):
```
python3 <skill-base>/scripts/migrate_system_version.py <name> --check
```
Exit codes: 0 = already migrated, 1 = needs migration, 2 = missing campaign/state.md.

If exit 1, this campaign predates the `**System Version:**` field. Look up the default version from the campaign's system module (`systems/<system>/system.md → ## System Versions`) and ask the GM:

> *"Campaign '\<name\>' predates the system-version field. Stamp it as version `<system-default>`? [Y/n]"*

If they confirm, run:
```
python3 <skill-base>/scripts/migrate_system_version.py <name> --version <chosen> --yes
```
The migrator backs up `state.md` to `state.md.backup-pre-system-version-<timestamp>` before writing. Idempotent — safe to re-run.

Skip this step if exit 0 or if the system declares no versions.

**Step 4 — Read these three files:**
1. `~/open-tabletop-gm/campaigns/<name>/state.md`
2. `~/open-tabletop-gm/campaigns/<name>/world.md`
3. `~/open-tabletop-gm/campaigns/<name>/npcs.md`

After reading `state.md`, check `## Session Flags` for `roll_mode:`. If the field is missing (legacy campaign predating the flag), ask once: *"Dice rolls — `players` (default: players roll their own PCs and you wait) or `auto` (you roll everything openly)?"* Write the answer as `roll_mode: players|auto` to `## Session Flags`. Default to `players` if no answer. See SKILL.md → Dice convention for the in-session behaviour.

Also read `state.md → ## Pinned Facts` and keep it hot for the whole session. These are stable soft facts the table has chosen never to forget (a promise made, a dead relative's name, a house rule, a running joke, a detail the player flagged as mattering). Unlike Live State Flags, they don't change turn-to-turn — they are standing canon. Weave them in when relevant and never contradict one; if a pinned fact is now wrong, correct it via `/gm pin` rather than silently overriding it. If the section reads *(none pinned yet)*, there's nothing to load.

**Sanity-check the arc pointer at load.** Look at `state.md → ## Campaign Arc`: if the current pointer's `outstanding_beats` are already cleared, or the last session plainly ended in the *next* beat's or chapter's location or situation, the pointer never advanced — surface it (*"the current beat/chapter looks finished; pick up in `<next>`?"*) instead of opening another scene in a beat that's already done. A pointer that never moves is exactly how a campaign quietly drifts off its own arc and starts improvising. (No-op for `type: sandbox` campaigns, which have no arc pointer.)

**Step 5 — Pull scene-context from the campaign graph.** Always run, even if you suspect `graph.json` doesn't exist — the script exits cleanly with a notice when uninitialized.
```
python3 <skill-base>/scripts/gm_graph.py scene-context \
  --campaign <name> \
  --place "<current-location-name-or-id>" \
  --present "<comma-separated-NPC-names-likely-present>" \
  --hops 2 \
  --at-session <current-session-N>
```
Identify `<current-location>` from `state.md → ## World State → location` (or the most recent location in `## Recent Events`). Identify `<present>` from the NPCs likely on-scene per `state.md` / `session-log.md`. `<current-session-N>` is `state.md → ## Session Count`.

Output is a focused subgraph (nodes by type + relationships block). **Internalize this subgraph before delivering the narration** — it is the authoritative source for who-relates-to-whom in the current scene. Do not re-read `npcs-full.md` for relationships you can answer from the subgraph.

If output reads `# graph not initialized` — graph hasn't been seeded for this campaign yet. **Graph init is a hard requirement, not deferrable.** The going-forward Continuity Archive compression rule (see `/gm save` Step 4) assumes graph.json is present and canonical for relational state; deferring init creates state-archive drift that compounds session-over-session. Run the init sub-flow before delivering the narration:

1. **Detect legacy.** A campaign is "legacy" if any of: `Session count > 1` in state.md header, OR `## Continuity Archive` has at least one `### Session N` entry, OR session-log.md is > 100 lines. A freshly-created campaign at `/gm new` time fails all three signals — do NOT classify it as legacy.

2. **Backup the campaign directory** (always — both fresh and legacy):
   ```
   cp -R ~/open-tabletop-gm/campaigns/<name> \
         ~/open-tabletop-gm/campaigns/<name>.backup-$(date +%Y%m%d-%H%M%S)
   ```
   Tell the GM the backup path explicitly so they can revert if needed.

3. **Run `/gm graph init <name>`** — first `gm_graph.py init --campaign <name>` (creates the empty `graph.json`), then propose seed nodes/edges from `npcs.md`, `world.md`, and `state.md` (Live State Flags + Active Quests + recent NPC dispositions). Show the GM a single approval block (counts by type + named entries) and ask for one go/no-go. After approval, batch-execute the `add-node` and `add-edge` calls. Use `--since N` matching when each node/edge first became canon.

4. **Validate** with a `scene-context` query at the current location to confirm the subgraph is reachable.

5. **(Legacy only)** Offer the one-time Continuity Archive compression pass:

   > *"This campaign is legacy ({session_count} sessions, {archive_count} archive entries). Now that `graph.json` is the canonical source for faction memberships, NPC dispositions, and typed-edge relationships, I can do a one-time pass to trim the existing `## Continuity Archive` entries of relational restatements that the graph now answers. Mechanical changes, plot beats, atmospheric/decision moments, and disclosed information stay in full. Estimated reduction: 5–30% of archive bytes. Backup is already at `<backup-path>`. Proceed? [y/n]"*

   - `y` → trim each archive entry surgically; keep the bullet structure; remove ONLY pure-relational restatements that have a corresponding edge in the just-initialized graph. Preserve: mechanical changes, plot beats, atmospheric moments, disclosed content, calibration material, off-screen world events. Add a one-line note at the top of `## Continuity Archive`: *"Compressed YYYY-MM-DD (graph init pass). Relational state is canonical in graph.json — entries below preserve mechanical changes, plot beats, disclosed content, atmospheric/decision moments, and calibration material."*
   - `n` → leave the archive untouched. The going-forward rule (per `/gm save`) still applies to NEW entries from this session forward.

   For fresh (non-legacy) campaigns: skip the offer entirely — there's nothing to compress yet, and the going-forward rule covers all future entries.

6. Re-run scene-context (now populated). Then proceed to Step 6 (narration).

**Step 6 — Deliver opening narration as plain text.** Do not run any bash commands. Do not read any more files. Just write the narration. Set the scene from what you read. End with a question to the player.

**Step 7 — Enter active GM mode.** `/gm` prefix not needed. Characters and system rules load on demand during the session.

---

## `/gm display <on|off> [--lan]`

Start or stop the display companion independently of session load.
- `on` → run `bash <skill-base>/display/start-display.sh`
- `on --lan` → run `bash <skill-base>/display/start-display.sh --lan`
- `off` → `kill $(cat <skill-base>/display/app.pid 2>/dev/null) 2>/dev/null`

---

## `/gm path [<new-path> | reset]`

View or configure where campaign and character data is stored. Wraps the `GM_CAMPAIGN_ROOT` env var (default `~/open-tabletop-gm`).

- No args → `python3 <skill-base>/scripts/path_config.py` and show output.
- New path → `python3 <skill-base>/scripts/path_config.py set <path>`. Confirm to user, then remind them the change only takes effect in new shells (or after they `source` their rc on macOS/Linux).
- `reset` → `python3 <skill-base>/scripts/path_config.py reset`.

Persistence is via shell rc on macOS/Linux and via `setx` on Windows. Existing campaigns are not auto-migrated; `paths.find_campaign()` handles legacy fallback + copy-on-access.

---

## `/gm update [--check]`

Pull the latest skill changes from `origin/main`.

- No args → `python3 <skill-base>/scripts/update_skill.py` and stream output (script prompts before pulling).
- `--check` → `python3 <skill-base>/scripts/update_skill.py --check` — report status without pulling.
- The script refuses to update if the working tree is dirty and uses `--ff-only` so it never silently merges divergent history.
- After a successful pull, remind the user to restart their GM session so the new `SKILL.md` and `SKILL-branches.md` are reloaded.

---

## ACTIVE — Narration Turn

Each player message during an active session:

1. If display running: run `check_input.py` first; merge any queued input with the player's message
2. Resolve the action narratively
3. If dice are needed: read `scripts/general.md` → run `dice.py` → narrate result
4. If display running: send narration via `send.py` (bundle all stat flags in one call)
5. If HP/conditions/slots changed: write them to the character sheet this turn (display or not), then, if the display is running, update it with the relevant `push_stats.py` partial flags
6. If an NPC handed out a job, or one was completed, abandoned or failed: update `state.md → ## Active Quests` now, not at `/gm save`

**Do not read scripts/general.md unless a roll is needed. Do not read scripts/startup.md unless sending to display.**

---

## `/gm combat start`

1. Read `<skill-base>/scripts/combat.md`
2. Collect combatants: name, HP, AC, type (pc/npc), and the system's initiative stat (`dex_mod` for dnd5e, `perception` for pf2e, `dex` for brp, `dex_mod` for cwn — see the table in `scripts/combat.md`)
3. Run `combat.py init '<JSON>' -c <campaign>` → store STATE_JSON in `state.md → ## Active Combat`, with a `Fallen:` line beneath it. Leave anything already on a previous fight's `Fallen` line out of the JSON, and give anyone already hurt both their current `hp` and their `max_hp`.
4. If display running: push turn order via `push_stats.py --turn-order`
5. Enter COMBAT state

## COMBAT — Turn

Each turn in combat:
1. Run `combat.py attack ... -c <campaign>` or `dice.py ... --vs attack|save|check -c <campaign>` as needed (scripts/combat.md already in context). Before an opponent's hit or effect lands, check the `Readied:` line in `## Active Combat` and apply any reaction it would change.
2. Run `tracker.py effect tick` for the active combatant
3. Write every HP change to the character sheet (PCs) or the `## Active Combat` block (opponents) this turn. A creature taken out goes on the `Fallen:` line.
4. If display running: update HP, conditions, turn pointer via `push_stats.py`
5. If display running: send narration via `send.py`
6. If two rounds or three turns have passed with no attack, damage or hostile action, the fight is over: go to `COMBAT — End`.

## COMBAT — End

Run this when every opponent is fallen, fled or surrendered, or the fight went quiet.

1. Confirm each PC's current HP is on their character sheet; run `tracker.py clear`
2. Clear turn order: `push_stats.py --turn-clear`
3. Narrate aftermath, award XP (read `scripts/character.md` for `xp.py`)
4. Clear `## Active Combat` in state.md
5. Return to ACTIVE state

---

## `/gm rest <short|long>`

1. Read `scripts/general.md` (calendar.py) + `scripts/combat.md` (tracker.py)
2. Follow rest procedure from `systems/<system>/system.md`
3. Run `calendar.py rest short|long` — it also spends the rest's time on timed effects (expiring what runs out) and, for a long rest, ends concentration. Do **not** run `tracker.py clear`: a rest does not cure lasting conditions or erase death saves. Without a calendar, run `tracker.py effect advance 1h` (short) or `8h` (long) instead, and after a long rest `tracker.py concentrate <name> break` for anyone still concentrating.
4. Update state.md in-world date
5. If display running: `push_stats.py --world-time` + HP/slot updates

---

## `/gm roll <notation>`

1. Read `scripts/general.md`
2. Run `python3 <skill-base>/scripts/dice.py <notation>`
3. Display output verbatim

---

## `/gm character new`

**First, offer the two build paths — call `AskUserQuestion`:** *"How do you want to build your character?"*
- `Step by step` → the guided flow below (steps 1–4). Use this when the player wants to make each choice deliberately, or already knows the exact build.
- `Describe it` → the prose path (step 0 below). Use this when the player would rather say who the character is in a sentence and let you assemble a legal sheet.

Default to `Step by step` if the question is dismissed. Either path lands in the same sheet and runs the same validation, calc, and write steps — the only difference is how the choices are gathered.

0. **Describe-it path.** Ask one open question: *"In a sentence or two, describe your character — who they are, how they fight or solve problems, where they come from. I'll build a legal, level-appropriate sheet from it and show you before anything's written."* Then:

   a. **Derive the build from the prose, model-side, using the active system's rules.** Read `systems/<system>/system.md` for the system's character model (its equivalents of class/role, species/origin, background, the ability/attribute method, and how the chosen system grants proficiencies, features, or spells). Map the description onto a legal chassis for this campaign's system and version: read the description for what the player actually cares about, and where the prose is silent, choose the most concept-fitting legal option and note it as a choice, not a fact. Never invent a detail the prose contradicts.

   b. **Validate against the system's legality before showing anything.** Everything derived must be legal for the campaign's system and version and its agreed starting level: every choice exists in the system (look up anything you're unsure of via the system's lookup, e.g. `systems/dnd5e/lookup.py`), the ability/attribute values come from a legal method, proficiencies/skills are actually granted by the chosen options (no double-dipping, no out-of-list picks), and any level-gated features or spells are available at this level. If the concept implies something illegal (a capstone feature at level 1, a specialization earlier than the system grants it), pick the closest legal equivalent and say so.

   c. **Present the derived sheet for one confirmation.** Show the full build — the system's identity fields, the ability/attribute values with the concept's priorities assigned, proficiencies, starting kit — and ask: *"This is what I read from your description. Change anything, or shall I roll it up?"* Let the player adjust any field in prose; re-validate after any change.

   d. **Converge into the shared flow.** On confirmation, run the name-uniqueness check (step 1), then continue at steps 2–4 (system creation procedure, calc, write). Do not re-ask questions the description already answered; only fill genuine gaps.

1. Read `scripts/character.md`. Ask the player for the character's name.

   **Name uniqueness check:** run `python3 <skill-base>/scripts/name_registry.py check "<name>"`. Exit 1 prints which prior campaign / session used the name, or which PC already has the same first name; surface as a non-blocking warning and ask the player to confirm or change. After write (step 4), call `name_registry.py add --name "<name>" --type pc --campaign <name> --session <current>`.
2. Follow character creation procedure from `systems/<system>/system.md`
3. Run `ability-scores.py` and `character.py calc`
4. Write character file; mirror to global roster; record name in registry (see step 1)
5. **Tie the character into the story.** Read `world.md` (adventure nodes, factions, NPCs) and pick one thread that connects to this character's pillar, background or role: someone who knows them, a faction that wants what they have, a place their past runs through. Write it as one line in the sheet's `## Character Pillar → Active hooks` and add it to `state.md → ## Open Threads & Rumours`, then make it surface in their first session. It is a connection in the world, not a new fact about the character: it never contradicts what the player wrote, and with no pillar it builds on background and role alone (the pillar itself stays blank). A character the story never reaches for drifts through the campaign as a passenger.

---

## `/gm save`

No script reads needed.
1. Write session events to `session-log.md`
2. Update `state.md` (location, quests, HP/resources, recent events, faction moves)
3. Update any `characters/*.md` that changed; mirror to `~/open-tabletop-gm/characters/`

   **Going-forward Continuity Archive compression rule (when `graph.json` exists for the campaign):** Continuity Archive bullets in state.md must NOT restate relational state the graph holds canonically.

   **Omit:**
   - "X is allied with Y" / "X is hostile to Y" — already a typed edge with `--since N`
   - "X is a member of faction F" / "X works for Y" / "X reports to Y" — already a `member_of` / `works_for` / `reports_on` edge
   - "Z saw the party's faces" — already a `hostile_to` / `surveils` edge
   - Faction memberships and NPC dispositions that haven't changed this session
   - Restated NPC profiles already in node tags + summary

   **Keep:**
   - Mechanical changes (XP, levels, items gained/spent, slots burned, HP deltas)
   - Plot beats (arc beat completions, named turning points)
   - Atmospheric / decision moments with no graph edge
   - Disclosed content (the WHAT was learned) even when the relational fact is graph-captured
   - Off-screen world events / faction moves
   - Calibration / GM Notes / cliffhangers

   Treat each bullet as one sentence with one job. If the only job is restating a graph edge, drop it. If it carries content + edge, keep the content half. The graph is queried at `/gm load` Step 4; the archive is queried for chronological narrative + mechanical state — they should not overlap.

4. **Campaign-graph relationship-shift sweep.** Skip if `graph.json` doesn't exist for this campaign. Otherwise scan this session's narration for relationship shifts that weren't captured live via `/gm graph add-edge` / `close-edge`. Look for moments matching:
   - New alliance, betrayal, or rivalry between named NPCs / factions
   - A shift in how the **party** stands toward an NPC or faction ("the Pale Court now reads the party as hostile", "Aldric came around and trusts them"). Draft these as `set-disposition --to <npc-or-faction> --level <allied/friendly/neutral/suspicious/hostile>` calls, matching the `standing` you push to the display and the NPC-disposition lines in `## Live State Flags`.
   - An NPC moving into / out of a location
   - A faction taking control of (or losing) a place
   - A character learning a secret
   - A quest / thread ending or being blocked

   For each candidate, draft an `add-edge` or `close-edge` call. Then **present the batch to the GM as a numbered list** and ask: *"Apply all? [y / pick / skip]"*

   - `y` → run all proposed calls via `python3 <skill-base>/scripts/gm_graph.py ...`
   - `pick` → GM names the numbers to apply (e.g. `1, 3, 5`); skip the rest
   - `skip` → don't apply any

   Always supply `--since <current-session-N>` from state.md. Never write proposed edges silently.

---

## `/gm end`

1. Run `/gm save`
2. Ask calibration question; update `## GM Style Notes` if new pattern emerged
3. Update `## World State` in state.md (threat arc, factions, in-world date)
4. If display running: `kill $(cat <skill-base>/display/app.pid 2>/dev/null) 2>/dev/null`

---

## `/gm list`

1. Glob `*/state.md` in `~/open-tabletop-gm/campaigns/`
2. Print table: campaign name | system | last session date | session count

---

## Past event / NPC lookup

When the player asks about something not in active context:
1. Read `scripts/general.md`
2. Run `campaign_search.py` with relevant keywords
3. Only read the full file if search returns insufficient context
