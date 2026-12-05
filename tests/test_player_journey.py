"""Two sessions through the installed CLI, with a real Flask route for phone input."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def test_installed_player_journey(tmp_path):
    # Exercise Chinese paths even when the parent test runner has an ASCII filesystem encoding.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AGY_GM_", "GM_", "PLUGIN_"))}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), PYTHONDONTWRITEBYTECODE="1",
               PYTHONIOENCODING="ascii", PYTHONUTF8="1")
    from tests.install_environment import offline_packages
    with offline_packages():
        for key in ("UV_CACHE_DIR", "UV_OFFLINE", "UV_FIND_LINKS", "PIP_NO_INDEX", "PIP_FIND_LINKS"):
            env[key] = os.environ[key]
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()), str(tmp_path)],
                                cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def play(base):
    project = base / "Table with spaces"
    project.mkdir()
    os.chdir(project)
    subprocess.run([sys.executable, "-B", str(ROOT / "scripts/install_agy.py"), "--yes", "--project", str(project)],
                   check=True)
    plugin = project / ".agents/plugins/agy-tabletop-gm"

    def gm(tool, *args):
        cmd = [sys.executable, "-B", str(plugin / "scripts/gm.py"), tool, *args]
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=25)
        assert result.returncode == 0, (cmd, result.stderr)
        return result.stdout

    expected_python = project / ".agents/agy-gm-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    assert Path(gm("--python").strip()) == expected_python
    name = "雾港"
    camp = Path(gm("scripts/paths.py", "campaign-dir", name).strip())
    (camp / "characters").mkdir(parents=True)
    for file in ("state.md", "world.md", "npcs.md", "session-log.md"):
        shutil.copy2(plugin / "templates" / file, camp / file)
    state = camp / "state.md"
    state.write_text("# 雾港\n**System Module:** dnd5e\n**System Version:** 2024\n" +
                     state.read_text(encoding="utf-8"), encoding="utf-8")
    assert name in gm("scripts/paths.py", "list")
    card = gm("systems/dnd5e/character.py", "calc", "--class", "fighter", "--level", "1", "STR=15",
              "DEX=12", "CON=14", "INT=10", "WIS=10", "CHA=8", "-c", name)
    assert "HP (level 1): 12" in card and "Hit Dice: 1d10" in card
    sheet = camp / "characters/小林.md"

    def save_sheet(hp, hit_dice):
        sheet.write_text(f"# 小林\n- **HP:** {hp} / 12\n- **Hit Dice:** 1d10 (remaining: {hit_dice})\n",
                         encoding="utf-8")

    # The fighter reaches the bridge already wounded and has spent today's Hit Die.
    save_sheet(9, 0)
    gm("scripts/autosave_checkpoint.py", "--bind", name, "--session-id", "first")
    gm("scripts/session_recap.py", "begin", "--campaign", name)

    import importlib.util
    app_spec = importlib.util.spec_from_file_location("display_for_journey", plugin / "display/gm-display-app.py")
    app = importlib.util.module_from_spec(app_spec)
    app_spec.loader.exec_module(app)
    client = app.app.test_client()
    assert client.post("/chunk", json={"campaign": name}).status_code == 204
    action = "我挡住桥上的石像，让大家先过。"
    assert client.post("/player-input", json={"character": "小林", "text": action}).status_code == 204
    batch = json.loads(gm("scripts/gm_display_turn.py", "poll", "--json", "--consumer", "first"))
    assert batch["lines"] == ["[小林]: " + action]
    actors = [{"name": "小林", "hp": 9, "ac": 13, "dex_mod": 1, "type": "pc"},
              {"name": "石像", "hp": 8, "ac": 12, "dex_mod": 0, "type": "enemy"}]
    encounter = gm("scripts/combat.py", "init", json.dumps(actors), "-c", name)
    initiative = json.loads(encounter.split("STATE_JSON: ")[1])
    assert {actor["name"] for actor in initiative} == {"小林", "石像"}
    attack = gm("scripts/combat.py", "attack", "--atk", "4", "--ac", "12", "--dmg", "1d6", "-c", name)
    assert "vs AC 12" in attack and ("HIT" in attack or "MISS" in attack)
    # The bridge collapses at the end of the round. Record the resolved batch before acknowledging it.
    damage = int(gm("scripts/dice.py", "1d4", "--silent", "-c", name))
    assert 1 <= damage <= 4
    wounded_hp = 9 - damage
    save_sheet(wounded_hp, 0)
    log = camp / "session-log.md"
    log.write_text(f"## Session 1\n[batch {batch['batch_id']}] {action} 桥板断裂，小林受到 {damage} 点伤害。\n",
                   encoding="utf-8")
    assert json.loads(gm("scripts/gm_display_turn.py", "poll", "--json", "--consumer", "first")) == batch
    gm("scripts/gm_display_turn.py", "ack", str(batch["batch_id"]), "--consumer", "first")
    assert not json.loads(gm("scripts/gm_display_turn.py", "poll", "--json", "--consumer", "first"))["has_input"]

    gm("scripts/calendar.py", "-c", name, "init", "--time", "morning")
    clock = camp / "calendar.json"
    before_rest = json.loads(clock.read_text(encoding="utf-8"))
    rest = gm("systems/dnd5e/character.py", "rest", "long", "--level", "1", "--hd-remaining", "0",
              "--hp", str(wounded_hp), "--max-hp", "12", "-c", name)
    hp = int(re.search(r"HP: → (\d+) \(full\)", rest).group(1))
    hit_dice = int(re.search(r"Hit Dice: \+1 → (\d+) / 1", rest).group(1))
    assert "Long rest (2024 rules)" in rest and (hp, hit_dice) == (12, 1)
    assert "Long rest (+8 hours)" in gm("scripts/calendar.py", "-c", name, "rest", "long")
    assert json.loads(clock.read_text(encoding="utf-8"))["hour"] == before_rest["hour"] + 8
    save_sheet(hp, hit_dice)
    gm("scripts/gm_graph.py", "init", "--campaign", name)
    gm("scripts/gm_graph.py", "extract", "--campaign", name, "--last-session-only", "--deterministic", "--apply")
    gm("scripts/session_recap.py", "end", "--campaign", name)
    gm("scripts/autosave_checkpoint.py", "--unbind", "--session-id", "first")
    gm("scripts/autosave_checkpoint.py", "--bind", name, "--session-id", "second")
    recap = gm("scripts/session_recap.py", "diff", "--campaign", name, "--json")
    changes = json.loads(recap)["changes"]
    assert {(c["kind"], c["before"], c["after"]) for c in changes} == {("hp", 9, 12), ("hit_die", 0, 1)}
    assert sheet.is_file() and log.read_text(encoding="utf-8").count(f"[batch {batch['batch_id']}]") == 1
    gm("scripts/session_recap.py", "begin", "--campaign", name)
    assert gm("scripts/session_recap.py", "diff", "--campaign", name, "--json") == recap
    assert (camp / "graph.json").is_file()


if __name__ == "__main__":
    play(Path(sys.argv[1]))
