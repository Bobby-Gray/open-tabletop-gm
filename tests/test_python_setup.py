"""Installation consent and recovery through the shipped Python entry points."""
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from tests.install_environment import offline_packages

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import gm
import plugin_install
import python_runtime


def run(script, *args):
    return subprocess.run([sys.executable, "-B", str(script), *args], capture_output=True, encoding="utf-8")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith(("AGY_GM_", "GM_", "PLUGIN_")):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("AGY_GM_CAMPAIGN_ROOT", str(tmp_path / "global saves"))
    return tmp_path / "game with spaces"


def test_current_then_offline_uv_then_installed_python(tmp_path, monkeypatch):
    modern = (3, 12, 1)
    old = (3, 9, 19)
    system = tmp_path / ("python3.12.exe" if os.name == "nt" else "python3.12")
    system.touch(mode=0o755)
    managed = tmp_path / "managed python"
    versions = {sys.executable: modern, str(managed): modern, str(system): modern}
    monkeypatch.setattr(python_runtime, "python_info", lambda p: (versions[p], p, p))
    monkeypatch.setattr(python_runtime.os, "get_exec_path", lambda: [str(tmp_path)])
    monkeypatch.setattr(python_runtime.shutil, "which", lambda name: "uv" if name == "uv" else None)
    calls = []

    def uv_find(command):
        calls.append(command)
        return str(managed)

    monkeypatch.setattr(python_runtime, "_output", uv_find)
    assert python_runtime.select_python()[1] == sys.executable
    assert not calls
    versions[sys.executable] = old
    assert python_runtime.select_python()[1] == str(managed)
    assert {"--managed-python", "--offline", "--no-python-downloads"} <= set(calls[0])
    versions[str(managed)] = old
    assert python_runtime.select_python()[1] == str(system)
    versions[str(system)] = old
    with pytest.raises(RuntimeError, match=r"3\.9\.19.*3\.13\.x"):
        python_runtime.select_python()


def test_consent_is_read_only_and_first_feature_resumes(workspace, monkeypatch):
    # No installation directory, campaign or environment is created by a preview or refusal.
    installer = ROOT / "scripts/install_agy.py"
    proposed = run(installer, "--project", str(workspace))
    assert proposed.returncode == 3
    install_plan = json.loads(proposed.stderr.splitlines()[0])
    assert install_plan["base_python"] == sys.executable
    assert install_plan["scope"] == "project"
    assert install_plan["environment"] == str(workspace / ".agents/agy-gm-env")
    assert not workspace.exists()

    marker = workspace / ".agents/agy-gm-project.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"data_root":"saves"}', encoding="utf-8")
    monkeypatch.setenv("AGY_GM_WORKSPACE", str(workspace))
    launcher = ROOT / "scripts/gm.py"
    assert run(launcher, "scripts/dice.py", "1d1", "--silent").stdout.strip() == "1"
    original = ["scripts/gm_graph.py", "extract", "--campaign", "Harbor", "--deterministic"]
    response = run(launcher, *original)
    assert response.returncode == 3
    plan = json.loads(response.stderr)
    assert plan["packages"] == ["PyYAML>=6,<7"]
    assert run(launcher, "--prepare", "core", "--confirm", "stale plan").returncode == 3
    assert list(marker.parent.iterdir()) == [marker]
    assert not (workspace / "saves").exists()
    with offline_packages():
        prepared = run(launcher, "--prepare", "core", "--confirm", plan["token"])
        assert prepared.returncode == 0, prepared.stderr
    assert run(launcher, *original).returncode == 0
    assert json.loads(run(launcher, "--check", "core").stdout)["action"] == "reuse"
    assert not (workspace.parent / "global saves").exists()


def test_rebuild_failure_restores_existing_environment(workspace, monkeypatch):
    env = workspace / ".agents/agy-gm-env"
    env.mkdir(parents=True)
    original = b"home = /former/python\n"
    (env / "pyvenv.cfg").write_bytes(original)
    plan = gm._environment_plan(env, "core", installer=True)
    assert plan["action"] == "rebuild"

    def fail(partial, _plan):
        partial.mkdir()
        (partial / "unfinished").touch()
        raise RuntimeError("interrupted dependency setup")

    with monkeypatch.context() as patch:
        patch.setattr(gm, "_install_packages", fail)
        with pytest.raises(RuntimeError, match="interrupted dependency setup"):
            gm.prepare(env, token=plan["token"], installer=True)
    assert (env / "pyvenv.cfg").read_bytes() == original
    assert not (env / "unfinished").exists()
    # Simulate a process killed after journaling its first, partial environment.
    other = workspace / "elsewhere/venv"
    other.mkdir(parents=True)
    (other / "partial-installation").touch()
    journal = gm._transaction_dir(other)
    journal.mkdir()
    (journal / "state.json").write_text(json.dumps({"environment": str(other), "had_environment": False}),
                                       encoding="utf-8")
    recovered = gm._environment_plan(other, "core")
    assert recovered["recover_interrupted_setup"] and recovered["action"] == "create"
    with offline_packages():
        assert gm.ready(gm.prepare(other, token=recovered["token"]))
    assert not journal.exists() and not (other / "partial-installation").exists()


@pytest.mark.parametrize("component", [".agents", ".agents/plugins", ".agents/skills", ".agents/agy-gm-env"])
def test_external_project_install_directories_are_rejected_before_writes(workspace, monkeypatch, component):
    external = workspace.parent / "external folder"
    external.mkdir()
    link = workspace / component
    link.parent.mkdir(parents=True)
    link.symlink_to(external, target_is_directory=True)
    installer = ROOT / "scripts/install_agy.py"
    proc = run(installer, "--yes", "--project", str(workspace))
    assert proc.returncode == 2 and "Project installation path leaves" in proc.stderr
    assert not list(external.iterdir())
    if component in (".agents", ".agents/agy-gm-env"):
        marker = workspace / ".agents/agy-gm-project.json"
        marker.write_text('{"data_root":"saves"}', encoding="utf-8")
        before = list(external.iterdir())
        monkeypatch.setenv("AGY_GM_WORKSPACE", str(workspace))
        proc = run(ROOT / "scripts/gm.py", "--prepare", "core", "--yes")
        assert proc.returncode == 2 and "Project installation path leaves" in proc.stderr
        assert list(external.iterdir()) == before


def test_doctor_executes_installed_extractor(workspace, monkeypatch, capfd):
    source = workspace.parent / "development copy"
    source.mkdir()
    plugin_install.build_release(ROOT, source)
    plugin_install.deploy(source, workspace / ".agents", "plugin", "link", project=True)
    with offline_packages():
        gm.prepare(gm.environment_dir(workspace), yes=True)
    monkeypatch.setenv("AGY_GM_WORKSPACE", str(workspace))
    assert plugin_install.doctor(workspace / ".agents", workspace) == 0
    (source / "scripts/graph_extract_deterministic.py").write_text("raise SystemExit('bad installed command')\n",
                                                                  encoding="utf-8")
    assert plugin_install.doctor(workspace / ".agents", workspace) == 1
    assert "bad installed command" in capfd.readouterr().err


def test_real_docx_group_and_same_import_command(workspace, monkeypatch):
    wheelhouse = os.environ.get("TABLETOP_TEST_WHEELHOUSE")
    if not wheelhouse:
        pytest.skip("native-cli supplies wheels for python-docx and its platform dependencies")
    links = Path(wheelhouse).resolve().as_uri()
    for key, value in {"PIP_FIND_LINKS": links, "PIP_NO_INDEX": "1", "UV_FIND_LINKS": links,
                       "UV_OFFLINE": "1", "UV_CACHE_DIR": str(workspace.parent / "uv cache")}.items():
        monkeypatch.setenv(key, value)
    launcher = ROOT / "scripts/gm.py"
    book = workspace.parent / "Word book.docx"
    # The three mandatory WordprocessingML parts constitute a real, readable document.
    with ZipFile(book, "w") as doc:
        doc.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                     'wordprocessingml.document.main+xml"/></Types>')
        doc.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                     'officeDocument" Target="word/document.xml"/></Relationships>')
        doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                     '<w:body><w:p><w:r><w:t>Fog Harbor</w:t></w:r></w:p></w:body></w:document>')
    original = ["scripts/import_campaign.py", str(book), "--chunk", "0"]
    missing = run(launcher, *original)
    assert missing.returncode == 3
    plan = json.loads(missing.stderr)
    assert plan["group"] == "docx" and plan["scope"] == "global"
    assert "python-docx>=1,<2" in plan["packages"]
    prepared = run(launcher, "--prepare", "docx", "--confirm", plan["token"])
    assert prepared.returncode == 0, prepared.stderr
    assert run(launcher, *original).stdout.strip() == "Fog Harbor"
