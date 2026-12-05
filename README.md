# agy-tabletop-gm

<div align="center">
  <img src="docs/icons/logo_primary_fullcolor.png" width="240" alt="agy-tabletop-gm">
</div>

An Antigravity-native multi-system tabletop RPG Game Master plugin (`v1.0.0`). Evolved from [`open-tabletop-gm`](https://github.com/Bobby-Gray/open-tabletop-gm) and synced with [`claude-dnd-skill`](https://github.com/neuralinitiative/claude-dnd-skill) `v2.7.0`, rebuilt cleanly around Antigravity's plugin loader, progressive skill loading, and player-selected Gemini 4 hosting.

D&D 5e (`2014` SRD 5.1 & `2024` SRD 5.2 with Weapon Mastery) ships alongside PF2e-compatible (ORC), Basic Roleplaying (BRP), and a cyberpunk module compatible with Cities Without Number (`cwn`). Add any other TTRPG by dropping in a module — see [SYSTEM-PORTING.md](SYSTEM-PORTING.md).

![agy-tabletop-gm display companion](docs/screenshots/demo-v3.gif)

---

## What It Brings

- <img src="docs/icons/scroll.png" height="18"> **Persistent plain-Markdown campaigns** — state, world, NPCs, character sheets, `## Pinned Facts`, `## Live State Flags`, and Lazy-Corpus `source/<id>.md` chapters survive across sessions under `~/agy-tabletop-gm/` (or `<project>/data/` in `--project` installs).
- <img src="docs/icons/dagger.png" height="18"> **Python-resolved dice and mechanics** — dice, system-specific initiative & combat resolution, weapon mastery (`dnd5e 2024`), structured effect modifiers (`--mod`/`--on`/`--effects`), rests & calendar, SRD lookup, deterministic `session_recap.py`, rollable `oracle.py`, and cross-campaign `name_registry.py` (with CJK/Hangul honorific scanning & first-name clash detection).
- <img src="docs/icons/crystal_ball.png" height="18"> **Cinematic display companion** — optional Flask web app (`display/`) with live stat sidebar, scene detection, animated sky canvas, inline dice badges, multi-script TTS (`docs/SKILL-tts.md`), LAN player queue, and headless fail-quiet behavior when stopped.
- <img src="docs/icons/dragon.png" height="18"> **Four game systems out of the box** — `dnd5e` (`2014`/`2024`), `pf2e` (ORC), `brp`, and `cwn`, each with its own `system.md` rules layer and display sidebar manifest (`ui.json`).
- <img src="docs/icons/spellbook.png" height="18"> **Campaign relationship graph** — temporal typed-edge graph (`gm_graph.py`) with auto-pulled `scene-context`, deterministic `--apply` extraction, and corrupt-file backup guards.

---

## Supported Game Systems

| System | Module | Highlights |
|--------|--------|------------|
| **D&D 5e (`2014` & `2024`)** | `systems/dnd5e/` | Dual-ruleset character math, XP awards, SRD lookup, 2024 Weapon Mastery (`mastery.py`) & revised exhaustion |
| **PF2e-compatible (ORC)** | `systems/pf2e/` | Three-action economy, Perception/skill initiative, four degrees of success, Hero Points & Focus spells |
| **Basic Roleplaying (BRP)** | `systems/brp/` | d100 roll-under, DEX-rank combat order, Power Points & Sanity sidebar manifest |
| **Compatible with Cities Without Number** | `systems/cwn/` | 2d6 skill checks, 1d8 + DEX initiative, Trauma Die, Shock, System Strain & cyberpunk scenes (`ui.json`) |

All PF2e/BRP ORC notices live in `systems/pf2e/NOTICE` and `systems/brp/NOTICE`; Cities Without Number CC0 attribution lives in `systems/cwn/NOTICE`.

---

## Quick Start in Antigravity

### 1. Get the source

```bash
git clone https://github.com/Ninzero/open-tabletop-gm
cd open-tabletop-gm
```

### 2. Install

For a global installation, run the following command from the checkout. The installer builds a clean release from `release-files.txt`, prepares the plugin's Python environment, and passes the release to `agy plugin install`.

```bash
python3 -B scripts/install_agy.py
```

For a single project, use the project installer. Open that workspace in AGY to play. The default copy keeps the plugin and its Python environment under `.agents/` and stores campaigns in `data/`. Set `--data-dir saves` to choose another folder. Reinstallation preserves this setting.

```bash
python3 -B scripts/install_agy.py --project "/path/to/my campaign"
python3 -B scripts/install_agy.py --doctor --project "/path/to/my campaign"
```

Use `--doctor` alone to inspect the global installation. Developers can pass `--link` to install a link to their checkout. Links depend on the checkout remaining available. For hosts using standalone skills, `--mode skill --copy` installs the entry, its references, and command scripts. Full plugins also include the native companion agent and continuity hooks.

The installer uses the Python 3.10–3.x interpreter that launched it when possible. Otherwise it checks locally installed uv-managed Pythons, then the system (including the Windows `py` launcher). It shows the version, executable, scope, environment path and packages before asking for confirmation. Use `--yes` to approve an unattended installation. The global environment lives under the global data root at `.runtime/venv`; a project's environment lives at `.agents/agy-gm-env`.

Packagers can run `python3 -B scripts/install_agy.py --release-dir "/path/to/clean release"`, then run `agy plugin install .` in the release directory. With this native route, open `/gm` immediately. The first feature that needs a package asks for permission inside AGY, prepares the environment, and continues your request. Core saves and D&D use PyYAML, the display uses Flask and flask-cors, and Word uses python-docx. A PDF can use an existing `pdftotext` or the optional PyMuPDF reader.

### 3. Play

Start a new session in Antigravity:

```text
/gm                              # guided entry via native ask_question
/gm new iron-haven               # create an improvised world + dynamic arc
/gm import module.pdf saltmarsh  # extract a published adventure as a Lazy Corpus
/gm load iron-haven              # resume with state-diff recap + scene-context
```

Once loaded, speak normally in prose — no `/gm` prefix needed.

---

## Progressive 4-Layer Architecture

```text
agy-tabletop-gm/
  plugin.json                         # Antigravity plugin manifest
  VERSION                             # 1.0.0
  assets/logo.png                     # Plugin icon
  skills/gm/
    SKILL.md                          # L1 (always loaded, <= 8,500 chars)
    references/
      gm-core.md                      # L2 (Standards 1-13, Table Dials, Lazy-Corpus, display)
      commands-procedures.md          # Administration and occasional commands
      new.md, import.md, session.md   # Read when creating, importing or playing a campaign
      companions.md                   # L2 (opt-in isolated companion NPC rules)
  scripts/                            # L3 docs (startup, combat, general, character) + Python CLI
  systems/<id>/                       # L3 system.md + ui.json + system-specific tools
  templates/                          # Campaign Markdown & arc.md templates
  display/                            # Optional Flask SSE cinematic display & TTS
  docs/AGY-GUIDE.md                   # Antigravity architecture, install & Gemini 4 routing guide
```

The player selects the session model. Python handles mechanics, Hydrogen handles short text tasks, and companions inherit the host model. The GM consults Carbon once when a new setting has interdependent timelines, factions or outcomes, and can request advice on unexpected campaign-changing turns. Players choose whether to switch for module import. The [AGY guide](docs/AGY-GUIDE.md) covers model selection, storage, and installation modes.

---

## Commands At a Glance

| Command | Description |
|---------|-------------|
| `/gm new <name> [system]` | Generate world, starter NPCs, quests, and dynamic arc |
| `/gm load [name]` | Resume campaign, migrate system version tags, recap diff & graph context |
| `/gm save` / `/gm end` | Persist sheets, state, Continuity Archive, graph sweep & recap snapshot |
| `/gm import <file> [name]` | Chunk PDF/MD/TXT/DOCX into Lazy-Corpus `source/<id>.md` chapters + `corpus_check.py` |
| `/gm recap [snapshot\|diff]` | Deterministic party state-diff + in-character summary |
| `/gm oracle <ask\|event\|scene\|chaos>` | Mythic / Ironsworn / One Page Solo rollable oracles |
| `/gm pin [<fact>\|list\|remove <n>]` | Pin unchanging table canon in `state.md → ## Pinned Facts` |
| `/gm arc [status\|advance\|revise\|view]` | Steer or revise dynamic & structured arcs |
| `/gm graph <subcommand>` | Query or update temporal relationship graph (`scene-context`, `set-disposition`, `extract --deterministic --apply`) |
| `/gm registry <check\|clashes\|rebuild>` | Guard against duplicate NPC/PC names across scripts & campaigns |
| `/gm companion <add\|leave\|mode\|ask\|...>` | Opt-in autonomous NPC companion control |
| `/gm roll <notation>` / `/gm combat start` / `/gm rest short\|long` | Deterministic dice (with `--effects`), initiative & mastery, rests & calendar time |
| `/gm character new\|sheet\|import` / `/gm level up` | Character creation, sheet rendering & advancement |
| `/gm display` / `/gm path` / `/gm update` | Control display companion, configure `AGY_GM_CAMPAIGN_ROOT`, or pull plugin updates |

---

## Contributing & License

- **Contributing:** See [CONTRIBUTING.md](CONTRIBUTING.md) and [SYSTEM-PORTING.md](SYSTEM-PORTING.md).
- **License:** [AGPL-3.0-or-later](LICENSE). Copyright (c) 2026 Neural Initiative LLC.
