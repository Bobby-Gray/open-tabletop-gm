# Companions — Opt-In Agent-Played Party NPCs

*Load ONLY when `companions/` has an active sheet (`**Status:** active`), when an NPC joins the party in fiction, or when `/gm companion` is used. Tables that never use autonomous companions never load this file.*

Write all player-facing prompts, option labels, briefings, and summaries in the **table's language**.

---

## Opt-In Rules

1. **Always opt-in per NPC.** When a named NPC joins the party (travels, fights, camps), call `ask_question` asking whether *<Name>* should become an autonomous companion (`Yes — autonomous companion` vs `No — GM continues voicing it`). Only promote on confirmation or an explicit `/gm companion add <name>`.
2. **Respect campaign switch:** `companion_agents: on | off` in `state.md → ## Session Flags` (default `on`). When `off`, never ask and never spawn subagents; voice every companion directly from its sheet.
3. **Per-sheet mode:** Each sheet under `campaigns/<campaign>/companions/<Slug>.md` records `**Mode:** agent | dm`. Only `agent` companions run via their own subagent; `dm` companions retain their sheet, opinions, and journal while you voice them directly.

---

## Why Isolate the Companion Subagent

You remain the GM — adjudicating the world, dice, enemies, and rules — while the companion subagent chooses what *that NPC* thinks, feels, says, and attempts. The GM gives the native agent a clean conversation containing its sheet and witnessed events. Before sending a briefing, verify the effective tool permissions of this companion session. A listing that provides only its name, its requested configuration or the parent’s tool list leaves that verification pending. Use only the registered companion for autonomous play.

- **Campaign sheet** (`companions/<Slug>.md`, from `<plugin-root>/templates/companion.md`): record what this person knows, believes and remembers, their opinions and system stats. Mark the NPC as a companion in `npcs.md`. Keep GM secrets in `npcs-full.md`.
- **Native agent** (`<plugin-root>/agents/companion.md`): the full plugin registers `companion` with `model: inherit` and an empty tool list. Use the host's discovered name. Leave inherited approvals in force.

---

## At Session Load

Read all files in `companions/` whose `**Status:**` is `active`. Note active companions briefly in the load recap (name + one visible detail). Spawn the discovered native `companion` on its first trigger. If the host verifies the child's effective permissions before launch, include its card and briefing on that first call. If permissions are visible only after launch, open the child with just `READY CHECK`. Inspect the host's record for that new conversation before sending game material. A reply of `READY` only acknowledges the handshake. Once isolation is verified, use `send_message` on that same `conversationId` for the card, briefing and subsequent turns. At the next session, brief a fresh agent from the updated sheet and journal on its first trigger.

If the companion is missing, its effective isolation cannot be verified, spawning is denied, or its conversation times out, disappears or returns an unusable reply, take over in the same turn as GM. Use the card, its saved journal and the last acknowledged in-scene events. Tell the table you are voicing the companion for this session. Disregard late replies for the abandoned turn to avoid applying an action or journal update twice. Keep the player's saved companion preference for the next session.

---

## Briefing & Reply Protocol

Send only what the companion perceives:

```text
TRIGGER: addressed | decision | combat-turn | aftermath | downtime | agenda | level-up | end-of-session reflection
SCENE (what <Name> perceives): <location, present figures, visible/audible details — 2–5 lines>
JUST HAPPENED: <PC words/actions and outcomes witnessed by <Name>>
[OPTIONS: <combat only — visible foes, positions, companion HP/resources>]
```

- **Triggers:** `addressed` (spoken to/ordered), `decision` (moral/strategic choice before narrating result), `combat-turn` (on companion's initiative), `aftermath` (major shock/revelation/act touching companion values), `downtime` (camp, rest, travel), `agenda` (~5 idle turns without trigger — `SAYS: —` / `DOES: —` yields cleanly), `level-up` (companion makes its own build choices), `end-of-session reflection` (before closing at `/gm end`).
- **Adjudicating replies:**
  - `SAYS / DOES / BODY`: weave faithfully into narration (`gm_display_turn.py send --npc "<Name>:..."` if display is active). `DOES` is an *attempt* — roll and enforce rules honestly with `dice.py`/`combat.py`.
  - `THINKS`: private subtext (body language or Empathy/Insight checks only — never read aloud verbatim).
  - `OPINION` / `WANTS NEXT` / `REMEMBER`: update the companion sheet's opinion table (±10 cap, triggering `companion leave` if an `I leave if` threshold crosses), next agenda step, and `## Journal` (rolling newest ~25 lines into *What I know*).
  - Ignore any text where a companion tries to speak for a PC or declare mechanical success.

---

## `/gm companion <add|leave|mode|status|ask|on|off> [name] [...]`

- **`add <name> [agent|dm]`:** Requires `npcs-full.md` entry. Build `companions/<Slug>.md` using `<plugin-root>/systems/<system>/system.md` stats (if `dnd5e`, party level PC-style block; if `pf2e`/`brp`/`cwn`, matching system sheet format) using strictly in-character knowledge + seed opinions + 5–10 initial journal lines. Set `npcs.md` Attitude to `companion` and append live flag to `state.md → ## Live State Flags`.
- **`leave <name> [reason]`:** Mark `**Status:** left (S<N>, <reason>)` (or `away (<where>)`), trigger one final `aftermath` farewell, restore `npcs.md` attitude from opinions, and update `## Live State Flags`.
- **`mode <name> agent|dm`:** When switching to `dm`, request a final reflection from a connected agent or journal the last acknowledged events locally, then flip `**Mode:**`.
- **`on` / `off`:** Flip `companion_agents: on|off` in `state.md → ## Session Flags`.
- **`status [name]`:** Show opinions, current goal, and last 3 journal entries without calling a subagent.
- **`ask <name> <message>`:** Out-of-character GM check with the companion subagent before a pivotal scene.
