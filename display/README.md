# Tabletop GM live display

Open the display address on a TV, second monitor or player phone. Antigravity hosts the game. The display receives narration, dice, party stats and player actions over the project's own server.

## Start a table

Install the full plugin or standalone skill as described in the [setup guide](../docs/AGY-GUIDE.md). In the game project run `agy`, choose `/gm load` and select a display mode. For manual operation use the fixed commands below with the actual plugin root.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py start
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py status
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py register "Harbor"
```

Open the address printed by this instance. Use `start --lan` to include phones on the local network or `start --lan --tls` for HTTPS. For a self-signed certificate follow the instructions printed for that instance. Its token, protocol, port and logs live in its runtime directory. Cast the browser tab or mirror the screen to show the table on a TV.

## How it works

| Component | Role |
|---|---|
| `gm-display-app.py` | Flask server — receives `send.py` POSTs, strips ANSI/TUI chrome, detects scene from keywords, pushes via SSE |
| `autorun_wait.py` | Blocking wait for autorun mode — pure-python (TCC-safe), drives the turn loop between responses |
| `send.py` | Single pipeline for all display updates — narration, dice, NPC dialogue, stat changes, timed effects |
| `push_stats.py` | Bulk stat pushes (party load, turn order, world time, factions) |
| `check_input.py` | Reads ready player batches (autorun mode) — called at turn start |
| `dm_help.py` | One-shot hint fired by the ◈ GM Help button on the display |
| `audio.py` | Scans narration for SFX triggers; serves synthesized WAV files to browsers |
| `index.html` | Typewriter rendering, sky canvas, particle system, CSS gradient crossfades |

### Scene detection

The Flask server scans each text chunk for keywords and derives a scene:

| Scene | Keywords (sample) | Particles |
|---|---|---|
| Tavern / Inn | tavern, inn, hearth, ale, candle | Embers |
| Mine | mine, seam, shaft, ore | Dust |
| Forest | forest, wood, tree, hollow wood | Leaves |
| Dungeon | dungeon, corridor, torch | Dust |
| Temple | temple, shrine, altar, lantern | Smoke |
| Crypt | crypt, tomb, bones, undead | Smoke |
| Night | night, midnight, moon, star | Stars |
| Arcane | arcane, spell, rune, sigil | Sparks |
| Mountain | mountain, snow, blizzard | Snow |
| Ocean / Docks | ocean, sea, ship, wave, dock | Ripples |
| Desert | desert, sand, dune | Sand |
| City / Town | city, street, market | Rain |
| Cave | cave, grotto, stalactite | Mist |
| Swamp | swamp, bog, marsh | Mist |

Background gradient and particle type transition smoothly over ~2.5 seconds when the scene changes.

### Dynamic sky canvas

A canvas layer above the scene background renders a live sky driven by `world_time` data:

- **Time of day** — sun arcs from dawn through midday to dusk; crescent moon + twinkling stars at night; orange horizon at twilight
- **Weather** — calm (sparse clouds) → overcast → rainy → stormy (near-black); all affect cloud density, color, and opacity
- **Clouds** — 5 cloud objects drifting left, each rendered as 8 overlapping circles; wrap to opposite edge

Push world_time updates via `push_stats.py`:

```bash
python3 -B "<plugin-root>/scripts/gm.py" display/push_stats.py --world-time \
  '{"date":"19 Ashveil 1312 AR","day_name":"Moonday","time":"morning","season":"Long Hollow","weather":"calm"}'
```

Valid `time`: `dawn`, `morning`, `midday`, `afternoon`, `evening`, `dusk`, `night`
Valid `weather`: `calm`, `clear`, `overcast`, `rainy`, `stormy`

### Stat sidebar

The right sidebar tracks each party member in real time:

- **HP bar** — current / max, temp HP shown separately
- **XP bar** — progress to next level
- **AC** — armour class
- **Spell slots** — filled pips per level; drain on use, refill on restore
- **Conditions** — coloured pills (red = danger, amber = warn, blue = info, green = buff)
- **Concentration** — purple italic label when active
- **Timed effects** — green pills with live duration: `⧗ Web · 7 rnd` (rounds), `⧗ Disguise Self 1:45` (live countdown), `⧗ Hunter's Mark ∞` (indefinite)
- **Combat turn order** — initiative tracker with current actor highlighted
- **Factions** — party standings (Allied → Hostile)

Click any character's name to open the **full character sheet modal**: attacks, spells, features, inventory, with SRD lookup links on every spell and feature name.

### Timed effects

Effects are started and ended via `send.py` flags, bundled with narration:

```bash
# Start a round-based concentration spell
python3 -B "<plugin-root>/scripts/gm.py" display/send.py --effect-start "Aldric:Web:10r:conc" --stat-slot-use "Aldric:2" << 'DNDEND'
Aldric raises his hand and a thick curtain of webbing erupts across the corridor...
DNDEND

# Start a time-based effect (minutes — live countdown in sidebar)
python3 -B "<plugin-root>/scripts/gm.py" display/send.py --effect-start "Mira:Disguise Self:1h" << 'DNDEND'
Mira's features shift and blur, settling into an unfamiliar face.
DNDEND

# Narrative end (broken, dispelled, dropped)
python3 -B "<plugin-root>/scripts/gm.py" display/send.py --effect-end "Aldric:Web" << 'DNDEND'
The webs shred and fall as Aldric's concentration shatters under the blow.
DNDEND
```

**Duration formats:** `10r` (rounds, decremented server-side on turn advance), `60m` / `8h` (live browser countdown, auto-expires), `indef` (indefinite, cleared by `--effect-end` only).

Append `:conc` to mark as concentration — sets the concentration field and clears any previous concentration spell.

When a round-based effect expires naturally (reaches 0 on turn advance), the display shows an amber expiry block in the feed. Time-based effects expire when the browser countdown hits zero and call `POST /effects/expire` automatically.

**Headless fallback:** if the display is not running, use `tracker.py effect start/end/tick` — effects persist in `tracker.json` and expiry warnings print to terminal.

### Player input panel (autorun mode)

When autorun is enabled, a collapsible input panel appears at the bottom of the display. Players on any device can submit their action before their turn with a **one-tap send** (no separate stage/ready step), and a status strip tracks the turn — *Your move → Sending… → Sent → ✓ The GM has your move → narrating*. The `✓ The GM has your move` toast fires when `check_input.py` acknowledges a delivered batch, not just when it's staged. A pie-clock countdown shows the remaining wait window; the queued action is picked up automatically by `check_input.py` at turn start.

Device approval defaults to trusting any LAN device; set `GM_REQUIRE_APPROVAL=1` to restore the approve/deny gate.

Enable autorun:
```
/gm autorun on
```

**Player Settings (phone):** each device has a Settings view with a **Text Size** stepper (per-browser font scaling, anti-FOUC), a **Narration** length slider (250–2500 words → `POST /narration-pref`, surfaced to the GM as a `[[Narration length…]]` directive), and — when the device is bound to a PC — a **Rolls** toggle that flips that character between players-roll and GM-auto-roll (`POST /roll-pref`, surfaced as a `[[<Char> roll mode: …]]` directive). See SKILL.md → Dice convention for how those directives are honoured at the table.

### GM Help button

The ◈ button in the top-right corner fires a one-shot hint from `dm_help.py` — a single `--tutor` block appears in the feed with a tactical suggestion for the current situation. This is separate from tutor mode (`/gm tutor on`) which appends hints to every response.

AGY requests Gemini 4 Hydrogen for hints. Set `AGY_GM_LIGHT_MODEL` to a different installed model ID if needed. An explicit `AGY_GM_HINT_CMD` (also recognized as `OTGM_HINT_CMD`) receives the folded prompt on stdin and returns a hint on stdout. With AGY unavailable and no configured client, local dice, tracking and saves still work. `AGY_GM_HINT_TIMEOUT` sets the time limit in seconds.

### Sound effects

`audio.py` scans narration text server-side via compiled regex patterns. On a match it broadcasts `{"sfx": name}` to all connected browsers via SSE. The browser fetches the WAV file from `/audio/sfx/<name>` (synthesized on demand, cached after first request) and plays it via Web Audio API.

**12 effect types:** impact · sword · arrow · shout · thud · magic · coins · door · low_hum · fire · breath

Requires `numpy`. If numpy is not installed the module degrades silently — WAV endpoints return 404 and the Sound Effects toggle in the browser has no effect.

The Sound Effects toggle in the top-right corner of the display enables/disables SFX. The first click also satisfies the browser's autoplay policy for Web Audio.

### Text rendering

- DM output is sent chunk by chunk via `send.py` after each narration block
- ANSI escape codes and TUI chrome (borders, cost bars) are stripped server-side
- Characters render one at a time at ~18ms/char (typewriter effect)
- Gaps of >1.8 seconds between chunks start a new text block
- All previous responses remain visible and scroll naturally
- NPC dialogue renders with an amber border; dice results render in gold inline style; tutor hints render as collapsible parchment blocks

---

## Troubleshooting

- If the screen is empty, use the project's `gm_display_turn.py status` action, open its printed address, and register the selected campaign. Reconnecting browsers receive its tail and sidebar.
- For phones on the LAN, select LAN mode and permit the displayed port in the local firewall. In TLS mode install the certificate for this instance.
- For timed effects, inspect the player's effects in the runtime directory's `stats.json`. Enable Sound Effects in the browser to unlock Web Audio. Optional server-side audio uses NumPy.
- An optional POSIX PTY wrapper runs `agy` by default. Setting `GM_AGENT_CMD` explicitly chooses another interactive client.

## Send a turn and close the display

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py send --narration "The door opens." --stat-hp "Mira:8:17"
python3 -B "<plugin-root>/scripts/gm.py" scripts/gm_display_turn.py stop
```
