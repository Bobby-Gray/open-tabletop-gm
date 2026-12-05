"""Check runnable examples in the handbooks as installed, from a game workspace."""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = 'python3 -B "<plugin-root>/scripts/gm.py" '


def test_published_play_commands_use_fixed_launcher():
    published = set((ROOT / "release-files.txt").read_text(encoding="utf-8").splitlines())
    for path in sorted(published):
        if not path.endswith(".md"):
            continue
        for number, line in enumerate((ROOT / path).read_text(encoding="utf-8").splitlines(), 1):
            where = f"{path}:{number}"
            direct = re.search(r"\b(?:python3?|py)(?: -[3B])* +(?:\./)?(?:scripts|systems|display)/[\w./-]+\.py", line)
            if direct:
                assert direct.group().endswith(" scripts/install_agy.py"), where
            if LAUNCHER not in line:
                continue
            assert all(token not in line for token in ("$(", "<<", "&&")), where
            for target in re.findall(re.escape(LAUNCHER) + r"((?:scripts|systems|display)/[\w./-]+\.py)", line):
                assert target in published, f"{where}: {target}"


def test_dnd_examples_run_in_game_workspace_with_spaces(tmp_path, monkeypatch):
    for var in list(os.environ):
        if var.startswith(("AGY_", "GM_", "DND_", "CLAUDE_", "OTGM_", "PLUGIN_")):
            monkeypatch.delenv(var)
    home = tmp_path / "home"
    project = tmp_path / "game workspace"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    marker = project / ".agents/agy-gm-project.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"data_root": "saves"}', encoding="utf-8")
    name = "Harbor Watch"
    state = project / "saves/campaigns" / name / "state.md"
    state.parent.mkdir(parents=True)
    state.write_text("**System Module:** dnd5e\n**System Version:** 2024\n", encoding="utf-8")
    release = tmp_path / "installed rules plugin"
    subprocess.run([sys.executable, "-B", str(ROOT / "scripts/install_agy.py"),
                    "--release-dir", str(release)], cwd=project, check=True, capture_output=True)
    guide = (release / "systems/dnd5e/system.md").read_text(encoding="utf-8")
    for snippet, expected in (("pointbuy --check", "27"), ("character.py rest long", "HP"),
                              ("combat.py masteries", "Topple")):
        # Take the actual example, including any quoting of its placeholders.
        command = next(part for part in re.split(r"[`\n]", guide)
                       if part.startswith(LAUNCHER) and snippet in part)
        argv = shlex.split(command, comments=True)
        argv[0] = sys.executable
        argv = [arg.replace("<plugin-root>", str(release)).replace("NAME", name) for arg in argv]
        result = subprocess.run(argv, cwd=project, capture_output=True, encoding="utf-8", timeout=15)
        assert result.returncode == 0, result.stderr
        assert expected.lower() in result.stdout.lower(), result.stdout
