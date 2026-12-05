# Antigravity GM setup and play

The full plugin registers the `gm` skill, the optional native `companion` agent, and session hooks. The standalone skill includes the same rules, templates and local game tools.

## Installation

Clone `Ninzero/open-tabletop-gm` and run one of these commands from the checkout.

```bash
# Global installation through the native AGY plugin manager
python3 -B scripts/install_agy.py
# Self-contained copy inside a campaign project
python3 -B scripts/install_agy.py --project "/path/to/My Table"
# Optional isolated project save root
python3 -B scripts/install_agy.py --project "/path/to/My Table" --data-dir saves
# Developer link to this checkout
python3 -B scripts/install_agy.py --link
```

Open a fresh AGY session in the game project and invoke `/gm`. Project copies live under `.agents/plugins/agy-tabletop-gm`; standalone installations use `--mode skill`. Development links depend on the original checkout remaining at the linked path. Companion agents and hooks require the full plugin. Global host discoveries live under `~/.gemini/config/`. [AGY plugin discovery](https://antigravity.google/docs/plugins)

The installer prepares a directory from the release file list before a native install. To distribute the same files, run `python3 -B scripts/install_agy.py --release-dir "/path/to/release"` with an unused destination. In that prepared directory you can run `agy plugin install .`. Run `python3 -B scripts/install_agy.py --doctor` (add `--project "/path/to/My Table"` for a project) to check the installed version, layout and dependencies. For a standalone global skill, use the installer with `--mode skill` to install under `~/.gemini/config/skills/gm/`. Use the same target when uninstalling with `--uninstall`.

## Saves and Python

A project marker at `.agents/agy-gm-project.json` selects its data root (default `data/`). Its campaigns, roster, display credentials and pending input belong to the project even when an inherited environment points to global saves. Global mode defaults to `~/agy-tabletop-gm/` and recognizes valid legacy campaigns under `~/open-tabletop-gm/`. To see available campaigns and their actual locations, run:

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/paths.py list
python3 -B "<plugin-root>/scripts/gm.py" scripts/paths.py runtime-dir
python3 -B "<plugin-root>/scripts/gm.py" --python
```

Replace the quoted root with the installed path. The launcher uses the plugin's private interpreter for play, graph extraction, hooks and display subprocesses. The deterministic save step needs PyYAML. On first preparation the installer prefers `uv`; without it, the installer uses Python's `venv` and its own `pip`. Keep the project environment with the project. Rerun the installer after moving a project if its environment needs rebuilding. Ordinary AGY conversations do not install dependencies. Use `gm.py --prepare display` or `gm.py --prepare pdf` through the same Python launcher for those optional features.

## What the GM reads

| Entry | Material opened |
|---|---|
| Bare `/gm` | The skill's entry menu |
| `/gm roll` | The skill and the dice launcher call |
| New or load | The matching procedure in `references/`, GM core, selected system and current campaign files |
| Combat | The selected system and `scripts/combat.md` |
| Active companion | Its card, journal and `references/companions.md` |
| Imported adventure | Only the active chapter during play |

References are relative to the directory containing `SKILL.md`. Standalone copies carry their executable tree there too. The same two-level loading works in a linked checkout and a full plugin.

## Models, companions and approvals

- Local Python resolves rolls, initiative, checks, timers, searches, graph writes and deterministic saves.
- Optional hints and `gm_graph.py extract --llm` request Hydrogen. Short tier names expand to AGY model IDs. Explicit client commands use `AGY_GM_HINT_CMD` or `AGY_GM_EXTRACT_CMD`. Without either AGY or an explicit client, mechanical play and the deterministic graph extractor remain available.
- The player selects the GM model, usually Neon. Worldbuilding, ordinary scenes, battles and planned events stay in that session. For a new import on a known non-Carbon model, the GM may suggest switching once. The player can use their current model immediately. The import records the exact model ID across chunks. On resuming with a different tier, the GM waits for the player to restore their choice. If the host omits the ID, the player confirms their session.
- When an unexpected choice redirects the campaign, the GM can request Carbon to consider faction reactions and consequences. The original GM presents the outcome and the player chooses the next action. If Carbon is unavailable, the GM tells the table and continues the same turn. The player decides whether to try again. A successful CLI result may omit the responding model ID.
- On joining, each NPC needs opt-in. A campaign can turn agents off. An isolated companion inherits its GM's model, receives only witnessed information and its own sheet, and reuses its agent conversation until the session ends. The GM carries its journal into the next session. Use GM portrayal when isolation is unavailable. [AGY custom agents](https://antigravity.google/docs/subagents)
- Display polling and sending use fixed `gm_display_turn.py` subcommands. Keep approvals scoped to the requested command and arguments. SessionStart and Stop bind checkpoints to the host conversation that loaded the campaign.

## Display and artifacts

Use `/gm display start` and open the address shown by that project's server. Choose Vellum or Editorial on the device. Both support on-screen rolls for players without phones. The project runtime holds the input batches and endpoint used by the GM and LAN dice clients. To inspect or stop only this table, use `/gm display status` or `/gm display stop`.

For a relationship diagram, ask for `/gm graph list --mermaid`. For scene art, use `/gm illustrate`. Keep generated visuals and the art brief under the resolved campaign's `assets/` for the next session. If the host cannot generate an image, the GM returns the saved brief.
