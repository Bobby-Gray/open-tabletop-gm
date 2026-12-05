"""Exercise the commands a release actually gives the native host's shell."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("launcher", ["python", "py"] if os.name == "nt" else ["python"])
def test_shipped_hook_commands_with_only_one_python_name(tmp_path, monkeypatch, launcher):
    home = tmp_path / "test home"
    home.mkdir()
    for var in list(os.environ):
        if var.startswith(("AGY_", "GM_", "DND_", "CLAUDE_", "OTGM_", "PLUGIN_")):
            monkeypatch.delenv(var)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "local"))
    monkeypatch.setenv("APPDATA", str(home / "roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "config"))

    release = tmp_path / "installed plugin"
    subprocess.run([sys.executable, "-B", str(ROOT / "scripts/install_agy.py"),
                    "--release-dir", str(release)], cwd=home, check=True, capture_output=True)
    if os.name == "nt" and launcher == "python":
        # A real Windows venv supplies python.exe without a python3.exe alias.
        venv.EnvBuilder(with_pip=False).create(tmp_path / "interpreter")
        command_path = tmp_path / "interpreter/Scripts"
    elif os.name == "nt":
        py = shutil.which("py")
        if not py:
            pytest.skip("Windows Python launcher is not installed")
        command_path = Path(py).parent
        if any((command_path / file).is_file() for file in ("python.exe", "python3.exe")):
            pytest.skip("The installed py launcher shares a directory with python.exe")
    else:
        command_path = tmp_path / "commands"
        command_path.mkdir()
        (command_path / "python").symlink_to(sys.executable)
        for tool in ("sh", "dirname", "basename", "readlink"):
            (command_path / tool).symlink_to(shutil.which(tool))
    monkeypatch.setenv("PATH", str(command_path))
    assert shutil.which("python3") is None

    project = tmp_path / "project with spaces"
    marker = project / ".agents/agy-gm-project.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"data_root": "saves"}', encoding="utf-8")
    state = project / "saves/campaigns/Harbor/state.md"
    state.parent.mkdir(parents=True)
    state.write_text("# Harbor\n\n## Session Flags\n- autosave: on\n\n绳结还在。\n", encoding="utf-8")
    def invoke(hooks, event, sid):
        payload = {"hookEventName": event, "workspacePaths": [str(project)],
                   "conversationId": sid, "continuationActive": False, "terminationReason": "NO_TOOL_CALL"}
        result = subprocess.run(hooks[event][0]["command"], shell=True, cwd=release,
                                input=json.dumps(payload), encoding="utf-8", capture_output=True,
                                timeout=hooks[event][0]["timeout"])
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    # Raw source installs and a Windows-built release may spell the path differently.
    packaged = json.loads((release / "hooks.json").read_text(encoding="utf-8"))
    source = json.loads((ROOT / "hooks.json").read_text(encoding="utf-8"))
    for index, manifest in enumerate([packaged] if packaged == source else [packaged, source]):
        hooks = manifest["gm-continuity"]
        session = f"native-hook-session-{index}"
        start = invoke(hooks, "SessionStart", session)
        assert session in start["injectSteps"][0]["systemMessage"]["systemMessage"]
        snapshots = {p: p.read_bytes() for p in project.rglob("*.autocheckpoint.md")}
        assert invoke(hooks, "Stop", "ordinary-conversation") == {"decision": "stop"}
        assert {p: p.read_bytes() for p in project.rglob("*.autocheckpoint.md")} == snapshots
        state.write_text(f"# Harbor\n\n## Session Flags\n- autosave: on\n\n绳结 {index}\n", encoding="utf-8")
        subprocess.run([sys.executable, "-B", str(release / "scripts/gm.py"),
                        "scripts/autosave_checkpoint.py", "--bind", "Harbor", "--session-id", session,
                        "--workspace", str(project)], cwd=project, check=True, capture_output=True)
        assert invoke(hooks, "Stop", session) == {"decision": "stop"}
        assert [f.read_bytes() for f in project.rglob("*.autocheckpoint.md")] == [state.read_bytes()]
    assert not list(release.rglob("*.autocheckpoint.md"))
