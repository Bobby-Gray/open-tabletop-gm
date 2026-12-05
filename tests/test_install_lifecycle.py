"""Isolated install, dependency, update and legacy campaign regressions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.install_environment import offline_packages

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import gm
import install_agy as installer
import path_config
import paths


class InstallLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        packages = offline_packages()
        packages.__enter__()
        cls.addClassCleanup(packages.__exit__, None, None, None)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gm install ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.project = self.base / "table one"
        self.root = self.project / ".agents"
        self.plugin = installer.target_path(self.root, "plugin")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AGY_", "GM_", "CLAUDE_PLUGIN", "PLUGIN_"))}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def run_cli(self, entry, *args, env=None):
        return subprocess.run([sys.executable, "-B", str(entry), *args], cwd=self.base, env=env,
                              capture_output=True, text=True, encoding="utf-8")

    def test_manifest_excludes_unpublished_ignored_and_user_files(self):
        source = self.base / "source"
        source.mkdir()
        installer.build_release(ROOT, source)
        for extra in ("scratch.txt", "display/key.pem", "data/notes.md", "display/extra.py"):
            (source / extra).write_text("synthetic", encoding="utf-8")
        stage = self.base / "release"
        stage.mkdir()
        info = installer.build_release(source, stage)
        files = {p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()}
        self.assertEqual(files, set(info["files"]) | {installer.RELEASE})
        self.assertFalse(any((stage / name).exists() for name in ("scratch.txt", "display/key.pem",
                                                                 "data/notes.md", "display/extra.py")))
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        (source / ".gitignore").write_text("/display/extra.py\n", encoding="utf-8")
        with (source / installer.ALLOWLIST).open("a", encoding="utf-8") as listed:
            listed.write("display/extra.py\n")
        with self.assertRaisesRegex(ValueError, "Git ignores"):
            installer.build_release(source, stage)

    def test_user_target_custom_saves_and_interrupted_upgrade(self):
        args = ["--yes", "--project", str(self.project)]
        self.assertEqual(installer.main([*args, "--doctor"]), 1)
        self.plugin.mkdir(parents=True)
        user_file = self.plugin / "own.md"
        user_file.write_text("player note", encoding="utf-8")
        self.assertEqual(installer.main(args), 2)
        self.assertEqual(installer.main([*args, "--uninstall"]), 2)
        self.assertEqual(user_file.read_text(encoding="utf-8"), "player note")
        self.plugin.rename(self.project / "own files")
        self.assertEqual(installer.main([*args, "--data-dir", "saves"]), 0)
        saved = self.project / "saves" / "campaigns" / os.fsdecode("雾港".encode("utf-8"))
        saved.mkdir()
        (saved / "state.md").write_text("# 雾港", encoding="utf-8")
        for command in (["list"], ["campaign-dir", saved.name]):
            query = self.run_cli(self.plugin / "scripts/paths.py", *command)
            self.assertEqual(query.returncode, 0, query.stderr)
            self.assertIn("雾港", query.stdout)
        self.assertEqual(installer.main(args), 0)
        config = self.root / paths.PROJECT_CONFIG_NAME
        self.assertEqual(json.loads(config.read_text(encoding="utf-8"))["data_root"], "saves")
        self.assertEqual(installer.main([*args, "--data-dir", ".agents/plugins"]), 2)
        previous = (self.plugin / installer.RELEASE).read_bytes()
        real_write = installer.write_json

        def fail_new_receipt(file, content):
            if file == installer._receipt(self.root, "plugin") and not getattr(fail_new_receipt, "failed", False):
                fail_new_receipt.failed = True
                raise OSError("simulated write interruption")
            real_write(file, content)
        with mock.patch.object(installer, "write_json", side_effect=fail_new_receipt):
            self.assertEqual(installer.main([*args, "--data-dir", "other"]), 2)
        self.assertEqual((self.plugin / installer.RELEASE).read_bytes(), previous)
        self.assertEqual(json.loads(config.read_text(encoding="utf-8"))["data_root"], "saves")
        self.assertEqual(installer.main([*args, "--doctor"]), 0)
        assert (self.plugin / "scripts").is_dir()
        unknown = self.plugin / "scripts" / "my tooling.py"
        unknown.touch()
        self.assertEqual(installer.main([*args, "--uninstall"]), 2)
        self.assertTrue(unknown.is_file())
        unknown.unlink()
        self.assertEqual(installer.main([*args, "--uninstall"]), 0)
        self.assertTrue((saved / "state.md").is_file())

    def test_copy_update_from_validated_release_and_relocated_workspace(self):
        self.assertEqual(installer.main(["--yes", "--project", str(self.project)]), 0)
        source = self.base / "new source"
        source.mkdir()
        installer.build_release(ROOT, source)
        manifest = installer.read_json(source / "plugin.json")
        manifest["version"] = "1.1.0"
        installer.write_json(source / "plugin.json", manifest)
        (source / "VERSION").write_text("1.1.0\n", encoding="utf-8")
        # Model an unpackaged checkout at the newer version.
        (source / installer.RELEASE).unlink()
        cmd = self.plugin / "scripts" / "update_skill.py"
        checked = self.run_cli(cmd, "--check", "--source", str(source))
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn("Available version: 1.1.0", checked.stdout)
        self.assertEqual((self.plugin / "VERSION").read_text(encoding="utf-8").strip(), "1.0.0")
        update = self.run_cli(cmd, "--yes", "--source", str(source))
        self.assertEqual(update.returncode, 0, update.stderr)
        moved = self.base / "moved table"
        self.project.rename(moved)
        installed = installer.target_path(moved / ".agents", "plugin")
        flags = [sys.executable, "-B", str(installed / "scripts" / "gm.py")]
        env = dict(os.environ, GM_CAMPAIGN_ROOT=str(self.base / "global"), PLUGIN_DATA=str(self.base / "shared"))
        for command, expected in (("mode", "project"), ("runtime-dir", str(moved / "data" / ".runtime"))):
            p = subprocess.run([*flags, "scripts/paths.py", command], cwd=self.base, env=env,
                               capture_output=True, text=True, encoding="utf-8", check=True)
            self.assertEqual(p.stdout.strip(), expected)
        self.assertFalse((self.base / "shared").exists())
        self.assertEqual(installer.main(["--doctor", "--project", str(moved)]), 0)

    def test_legacy_save_query_then_write_and_duplicate(self):
        legacy = self.home / "open-tabletop-gm" / "campaigns" / "old"
        legacy.mkdir(parents=True)
        (legacy / "state.md").write_text("# Old\n", encoding="utf-8")
        primary = self.home / "agy-tabletop-gm" / "campaigns" / "old"
        for command in (["scripts/paths.py", "list"], ["scripts/tracker.py", "-c", "old", "status"],
                        ["scripts/paths.py", "campaign-dir", "old"]):
            self.assertEqual(self.run_cli(ROOT / "scripts" / "gm.py", *command).returncode, 0)
        self.assertFalse(primary.exists())
        primary.mkdir(parents=True)
        self.assertEqual(paths.find_campaign("old"), legacy)
        result = self.run_cli(ROOT / "scripts" / "gm.py", "scripts/tracker.py", "-c", "old",
                              "condition", "add", os.fsdecode("小林".encode("utf-8")), "prone")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((legacy / "tracker.json").is_file())
        self.assertFalse((primary / "tracker.json").exists())
        (primary / "state.md").write_text("# New\n", encoding="utf-8")
        self.assertCountEqual(paths.list_campaigns(), [primary, legacy])
        result = self.run_cli(ROOT / "scripts" / "paths.py", "campaign-dir", "old")
        self.assertIn(str(legacy), result.stderr)
        self.assertEqual(Path(result.stdout.strip()), primary)

    def test_preexisting_and_user_edited_marker_survive_last_uninstall(self):
        args = ["--yes", "--project", str(self.project)]
        marker = self.root / paths.PROJECT_CONFIG_NAME
        self.root.mkdir(parents=True)
        original = b'{ "data_root": "custom", "players": 4 }\r\n'
        marker.write_bytes(original)
        self.assertEqual(installer.main(args), 0)
        self.assertEqual(installer.main([*args, "--mode", "skill"]), 0)
        self.assertEqual(installer.main([*args, "--mode", "skill", "--uninstall"]), 0)
        self.assertEqual(paths.read_project_config(marker)["mode"], "plugin")
        self.assertTrue(self.plugin.is_dir())
        self.assertEqual(installer.main([*args, "--uninstall"]), 0)
        self.assertEqual(marker.read_bytes(), original)

        marker.unlink()
        self.assertEqual(installer.main(args), 0)
        edited = b'{"data_root":"saves","mode":"plugin","custom":{"table":2}}\n'
        marker.write_bytes(edited)
        self.assertEqual(installer.main(args), 0)
        self.assertEqual(installer.main([*args, "--uninstall"]), 0)
        self.assertEqual(marker.read_bytes(), edited)

    def test_recover_interrupt_before_first_journal_preserves_unknown_files(self):
        args = ["--yes", "--project", str(self.project)]
        self.assertEqual(installer.main(args), 0)
        txn = installer._transaction(self.root, "plugin")
        txn.mkdir()
        note = txn / "unexpected"
        note.write_text("old unfinished write", encoding="utf-8")
        self.assertEqual(installer.main(args), 0)
        self.assertFalse(txn.exists())
        preserved = list(self.root.glob(".agy-tabletop-gm.interrupted-*/unexpected"))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_text(encoding="utf-8"), "old unfinished write")
        self.assertEqual(installer.main([*args, "--doctor"]), 0)

    def test_corrupt_marker_and_atomic_path_write_leave_previous_contents(self):
        args = ["--project", str(self.project)]
        self.assertEqual(installer.main(["--yes", *args]), 0)
        marker = self.root / paths.PROJECT_CONFIG_NAME
        original = marker.read_bytes()
        real_replace = Path.replace

        def fail_replace(file, target):
            if target == marker:
                raise OSError("simulated interrupted marker write")
            return real_replace(file, target)

        with mock.patch.object(Path, "replace", fail_replace):
            self.assertEqual(path_config.main([*args, "set", "saves"]), 2)
        self.assertEqual(marker.read_bytes(), original)
        marker.write_bytes(b'{"data_root":')
        with mock.patch.dict(os.environ, {"AGY_GM_WORKSPACE": str(self.project)}):
            with self.assertRaisesRegex(ValueError, "Invalid JSON"):
                paths.find_campaign("old")
        for command in (["show"], ["set", "alternative"], ["reset"]):
            result = self.run_cli(ROOT / "scripts" / "path_config.py", *args, *command)
            self.assertEqual(result.returncode, 2)
            self.assertIn(str(marker), result.stderr)
        self.assertEqual(marker.read_bytes(), b'{"data_root":')
        self.assertFalse((self.project / "alternative").exists())

    @unittest.skipIf(os.name == "nt", "POSIX login shell")
    def test_shell_persists_literal_dollars_quotes_and_spaces(self):
        target = self.base / """Club $5 with 'apostrophe' and "quotes" `echo text`"""
        with mock.patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
            path_config._set_unix(target)
        probe = subprocess.run(["sh", "-c", '. "$1" && printf "%s" "$AGY_GM_CAMPAIGN_ROOT"',
                                "test", str(self.home / ".zshrc")], capture_output=True,
                               text=True, encoding="utf-8", check=True)
        self.assertEqual(probe.stdout, str(target))

    def test_unicode_workspace_json_and_bindings_cross_filesystem_locales(self):
        project_name, saves_name, game = "中文团", "战役存档", "雾港"
        native = lambda value: os.fsdecode(value.encode("utf-8"))
        workspace = self.base / native(project_name)
        workspace_text = str(self.base / project_name)
        marker = workspace / ".agents" / paths.PROJECT_CONFIG_NAME
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps({"data_root": saves_name}, ensure_ascii=False), encoding="utf-8")
        (workspace / ".gitignore").touch()
        data = workspace / native(saves_name)
        campaign = data / "campaigns" / native(game)
        campaign.mkdir(parents=True)
        (campaign / "state.md").write_text("# 雾港\n## Session Flags\n- autosave: on", encoding="utf-8")

        result = self.run_cli(ROOT / "scripts/install_agy.py", "--yes", "--project", str(workspace))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(saves_name, result.stdout)
        self.assertIn(saves_name, (workspace / ".gitignore").read_text(encoding="utf-8"))
        self.assertEqual(installer.read_json(marker)["data_root"], saves_name)
        # In-process development installs also serialize the workspace into their journal.
        installer.deploy(ROOT, marker.parent, "skill", "link", project=True)
        self.assertIn("link", installer.ownership(marker.parent, "skill")["kind"])

        installed = installer.target_path(marker.parent, "plugin")
        launcher = installed / "scripts/gm.py"
        direct_hook = installed / "scripts/autosave_checkpoint.py"
        cli = ["scripts/autosave_checkpoint.py"]
        outside = dict(os.environ, GM_CAMPAIGN_ROOT=str(self.base / "global-data"),
                       PLUGIN_DATA=str(self.base / "shared-host"), AGY_GM_AUTOSAVE_EVERY="1")
        query = self.run_cli(launcher, "scripts/paths.py", "mode", env=outside)
        self.assertEqual((query.returncode, query.stdout.strip()), (0, "project"), query.stderr)
        runtime = data / ".runtime"

        for direct_mode, stop_mode in (("0", "1"), ("1", "0")):
            direct_env = dict(outside, PYTHONUTF8=direct_mode, PYTHONCOERCECLOCALE="0", LC_ALL="C",
                              LANG="C", PYTHONIOENCODING="ascii")
            stop_env = dict(direct_env, PYTHONUTF8=stop_mode)
            bound = self.run_cli(direct_hook, "--bind", native(game), "--workspace", str(workspace),
                                 "--session-id", "player-one", env=direct_env)
            self.assertEqual(bound.returncode, 0, bound.stderr)
            files = list((runtime / "sessions").glob("*.json"))
            self.assertEqual(len(files), 1)
            info = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(info["directory"], str(Path(workspace_text) / saves_name / "campaigns" / game))
            self.assertEqual(info["runtime"], str(Path(workspace_text) / saves_name / ".runtime"))

            event = json.dumps({"conversationId": "player-one", "cwd": str(self.base),
                                "workspacePath": workspace_text}, ensure_ascii=False).encode("utf-8")
            # The actual hook command may run from *outside* the project, in the global plugin.
            for hook in ([sys.executable, "-B", str(ROOT / "scripts/gm.py"), *cli],
                         [sys.executable, "-B", str(ROOT / "scripts/autosave_checkpoint.py")]):
                stopped = subprocess.run(hook, cwd=self.base, env=stop_env, input=event, capture_output=True)
                self.assertEqual(stopped.returncode, 0, stopped.stderr)
                self.assertEqual(json.loads(stopped.stdout)["decision"], "continue")
            self.assertEqual(len(list(runtime.glob("*.autocheckpoint.md"))), 1)
            self.assertFalse((self.base / "shared-host").exists())
            unbind = self.run_cli(direct_hook, "--unbind", "--session-id", "player-one", "--workspace",
                                  str(workspace), env=stop_env)
            self.assertEqual(unbind.returncode, 0, unbind.stderr)
            self.assertFalse(files[0].exists())

    def test_python_venv_pip_fallback_then_reuse(self):
        directory = self.base / "environment"
        with mock.patch.object(shutil, "which", return_value=None):
            python = gm.prepare(directory, yes=True)
        self.assertTrue(gm.ready(python))
        with mock.patch.object(shutil, "which", side_effect=AssertionError("expected reuse")):
            self.assertEqual(gm.prepare(directory), python)


if __name__ == "__main__":
    unittest.main()
