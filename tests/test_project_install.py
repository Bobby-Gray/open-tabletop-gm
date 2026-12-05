"""Tests for project-level self-contained installation (--project)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

from tests.install_environment import offline_packages

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import install_agy  # noqa: E402
import path_config  # noqa: E402


def _clean_env(fake_home: pathlib.Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "AGY_GM_WORKSPACE",
        "AGY_GM_CAMPAIGN_ROOT",
        "GM_CAMPAIGN_ROOT",
        "AGY_GM_RUNTIME_DIR",
        "GM_RUNTIME_DIR",
        "PLUGIN_DATA",
        "CLAUDE_PLUGIN_DATA",
        "AGY_HOME",
        "PWD",
    ):
        env.pop(key, None)
    env["HOME"] = str(fake_home)
    return env


class ProjectInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        packages = offline_packages()
        packages.__enter__()
        cls.addClassCleanup(packages.__exit__, None, None, None)

    def test_project_install_copy_default_and_gitignore_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            proj = tmp_path / "dnd-campaign"
            (proj / ".git").mkdir(parents=True)
            (proj / ".gitignore").write_text("# logs\n*.log", encoding="utf-8")

            rc = install_agy.main(["--yes", "--project", str(proj)])
            self.assertEqual(rc, 0)

            plugin_dir = proj / ".agents" / "plugins" / "agy-tabletop-gm"
            cfg_path = proj / ".agents" / "agy-gm-project.json"
            self.assertTrue((plugin_dir / "plugin.json").is_file())
            self.assertFalse(plugin_dir.is_symlink(), "--project should default to --copy")
            self.assertEqual(
                json.loads(cfg_path.read_text(encoding="utf-8")),
                {"version": 1, "mode": "plugin", "data_root": "data"},
            )
            for sub in ("campaigns", "characters", ".runtime"):
                self.assertTrue((proj / "data" / sub).is_dir())

            # Re-install should keep .gitignore idempotent.
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj)]), 0)
            gi_lines = (proj / ".gitignore").read_text(encoding="utf-8").splitlines()
            self.assertEqual(gi_lines, ["# logs", "*.log", "data/.runtime/"])

            self.assertEqual(install_agy.main(["--doctor", "--project", str(proj)]), 0)

    def test_project_paths_from_outside_and_inside_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            fake_home = tmp_path / "home"
            fake_home.mkdir()
            proj = tmp_path / "my-table"
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj)]), 0)

            copied_paths = proj / ".agents" / "plugins" / "agy-tabletop-gm" / "scripts" / "paths.py"
            env = _clean_env(fake_home)

            # Invoked from outside the project: __file__ / sys.argv[0] resolves project root.
            for subcmd, expected in (
                ("mode", "project"),
                ("data-root", str((proj / "data").resolve())),
                ("campaigns-dir", str((proj / "data" / "campaigns").resolve())),
                ("characters-dir", str((proj / "data" / "characters").resolve())),
            ):
                res = subprocess.run(
                    [sys.executable, str(copied_paths), subcmd],
                    cwd=tempfile.gettempdir(),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                self.assertEqual(res.stdout.strip(), expected)

            # Invoked from a subdirectory inside project using repo paths.py: cwd locates marker.
            nested = proj / "notes" / "session1"
            nested.mkdir(parents=True)
            res = subprocess.run(
                [sys.executable, str(SCRIPTS / "paths.py"), "data-root"],
                cwd=str(nested),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(res.stdout.strip(), str((proj / "data").resolve()))

    def test_project_link_mode_and_hooks_stdin_workspace_propagation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            fake_home = tmp_path / "home"
            fake_home.mkdir()
            proj = tmp_path / "linked-proj"
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj), "--link"]), 0)

            linked_plugin = proj / ".agents" / "plugins" / "agy-tabletop-gm"
            self.assertTrue(linked_plugin.is_symlink())
            self.assertEqual(linked_plugin.resolve(), ROOT.resolve())

            env = _clean_env(fake_home)
            res = subprocess.run(
                [sys.executable, str(linked_plugin / "scripts" / "paths.py"), "data-root"],
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(res.stdout.strip(), str((proj / "data").resolve()))

            camp_dir = proj / "data" / "campaigns" / "obsidian-rift"
            camp_dir.mkdir(parents=True, exist_ok=True)
            (camp_dir / "state.md").write_text(
                "# Campaign: obsidian-rift\n**System Module:** dnd5e\n\n## Session Flags\n- autosave: on\n",
                encoding="utf-8",
            )
            (proj / "data" / ".runtime" / "active-campaign.json").write_text(
                json.dumps({"name": "obsidian-rift"}),
                encoding="utf-8",
            )

            # Hook invoked outside proj with multi-root workspacePaths bridges AGY_GM_WORKSPACE.
            hook_res = subprocess.run(
                [sys.executable, str(SCRIPTS / "autosave_checkpoint.py")],
                input=json.dumps({
                    "hookEventName": "SessionStart",
                    "conversationId": "c-proj",
                    "workspacePaths": [tempfile.gettempdir(), str(proj)],
                }),
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            payload = json.loads(hook_res.stdout)
            steps = payload.get("injectSteps", [])
            self.assertEqual(len(steps), 1)
            msg = steps[0]["systemMessage"]["systemMessage"]
            self.assertIn("obsidian-rift", msg)

            # Stop hook with cwd/workspacePaths snapshots into proj/data/.runtime/.
            subprocess.run(
                [sys.executable, str(SCRIPTS / "autosave_checkpoint.py"), "--bind", "obsidian-rift",
                 "--session-id", "c-proj"],
                cwd=proj, env=env, check=True,
            )
            stop_res = subprocess.run(
                [sys.executable, str(SCRIPTS / "autosave_checkpoint.py")],
                input=json.dumps({
                    "conversationId": "c-proj",
                    "terminationReason": "NO_TOOL_CALL",
                    "workspacePaths": [str(proj)],
                }),
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(json.loads(stop_res.stdout), {"decision": "stop"})
            self.assertTrue(any((proj / "data" / ".runtime").glob("obsidian-rift-*.autocheckpoint.md")))

            # gm_display_turn.py via linked plugin preserves project runtime isolation outside proj.
            (proj / "data" / ".runtime" / ".input_queue").write_text("player queued move\n", encoding="utf-8")
            poll_res = subprocess.run(
                [
                    sys.executable,
                    str(linked_plugin / "scripts" / "gm_display_turn.py"),
                    "poll",
                    "--json",
                ],
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            poll_data = json.loads(poll_res.stdout)
            self.assertEqual(poll_data["lines"], ["player queued move"])

    def test_project_isolation_across_projects_and_global_legacy_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            fake_home = tmp_path / "home"
            (fake_home / "agy-tabletop-gm" / "campaigns" / "global-only").mkdir(parents=True)
            (fake_home / "open-tabletop-gm" / "campaigns" / "legacy-only").mkdir(parents=True)
            (fake_home / "open-tabletop-gm" / "characters").mkdir(parents=True)
            (fake_home / "open-tabletop-gm" / "characters" / "LegacyHero.md").write_text(
                "# LegacyHero\n", encoding="utf-8"
            )

            proj_a = tmp_path / "proj-a"
            proj_b = tmp_path / "proj-b"
            (proj_b / ".git").mkdir(parents=True)
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj_a)]), 0)
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj_b), "--data-dir", "saves"]), 0)

            camp_a = proj_a / "data" / "campaigns" / "camp-a"
            camp_a.mkdir(parents=True, exist_ok=True)

            # proj_b gitignore reflects custom --data-dir saves/.runtime/
            self.assertIn(
                "saves/.runtime/",
                (proj_b / ".gitignore").read_text(encoding="utf-8").splitlines(),
            )

            env = _clean_env(fake_home)
            paths_a = proj_a / ".agents" / "plugins" / "agy-tabletop-gm" / "scripts" / "paths.py"
            paths_b = proj_b / ".agents" / "plugins" / "agy-tabletop-gm" / "scripts" / "paths.py"

            # proj_a characters-dir must never fall back to legacy home even when empty.
            (proj_a / "data" / "characters").rmdir()
            char_res = subprocess.run(
                [sys.executable, str(paths_a), "characters-dir"],
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(
                pathlib.Path(char_res.stdout.strip()),
                (proj_a / "data" / "characters").resolve(),
            )
            self.assertNotIn("open-tabletop-gm", char_res.stdout)

            # proj_a must never fall back to global or legacy roots.
            for missing_name in ("global-only", "legacy-only"):
                res = subprocess.run(
                    [sys.executable, str(paths_a), "campaign-dir", missing_name],
                    cwd=tempfile.gettempdir(),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                resolved_cand = pathlib.Path(res.stdout.strip())
                self.assertEqual(resolved_cand, (proj_a / "data" / "campaigns" / missing_name).resolve())
                self.assertFalse(resolved_cand.exists())

            # proj_b must never see proj_a's campaign.
            res_b = subprocess.run(
                [sys.executable, str(paths_b), "campaign-dir", "camp-a"],
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(
                pathlib.Path(res_b.stdout.strip()),
                (proj_b / "saves" / "campaigns" / "camp-a").resolve(),
            )

            # write_canonical_tail via proj_a copy writes directly into proj_a/data/campaigns/camp-a.
            tail_script = (
                proj_a / ".agents" / "plugins" / "agy-tabletop-gm" / "display" / "write_canonical_tail.py"
            )
            subprocess.run(
                [
                    sys.executable,
                    str(tail_script),
                    "--campaign",
                    "camp-a",
                    "--json",
                    json.dumps([{"text": "Project-scoped tail entry"}]),
                ],
                cwd=tempfile.gettempdir(),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            tail_file = camp_a / "session_tail.json"
            self.assertTrue(tail_file.is_file())
            self.assertFalse((fake_home / "agy-tabletop-gm" / "campaigns" / "camp-a").exists())

    def test_start_display_workspace_detection_logic(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            proj = tmp_path / "display-proj"
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj), "--link"]), 0)

            start_sh = (proj / ".agents" / "plugins" / "agy-tabletop-gm" / "display" / "start-display.sh")
            env = _clean_env(tmp_path / "home")
            res = subprocess.run(
                ["bash", str(start_sh), "status"],
                cwd=tempfile.gettempdir(), env=env,
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertIn("Display stopped", res.stdout)
            self.assertTrue((proj / "data" / ".runtime" / "display.lock").exists())

    def test_path_config_project_mode_updates_json_not_shellrc(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            fake_home = tmp_path / "home"
            fake_home.mkdir()
            zshrc = fake_home / ".zshrc"
            zshrc.write_text("# sentinel\n", encoding="utf-8")

            proj = tmp_path / "cfg-proj"
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj)]), 0)

            env_keys = ("HOME", "AGY_GM_CAMPAIGN_ROOT", "GM_CAMPAIGN_ROOT", "AGY_GM_WORKSPACE")
            saved = {k: os.environ.get(k) for k in env_keys}
            os.environ["HOME"] = str(fake_home)
            os.environ.pop("GM_CAMPAIGN_ROOT", None)
            os.environ.pop("AGY_GM_WORKSPACE", None)
            # Even with AGY_GM_CAMPAIGN_ROOT set globally, --project updates project config only.
            os.environ["AGY_GM_CAMPAIGN_ROOT"] = str(tmp_path / "global-override-ignored")
            try:
                self.assertEqual(path_config.main(["--project", str(proj), "set", "saves"]), 0)
                cfg = json.loads((proj / ".agents" / "agy-gm-project.json").read_text(encoding="utf-8"))
                self.assertEqual(cfg["data_root"], "saves")
                self.assertEqual(zshrc.read_text(encoding="utf-8"), "# sentinel\n")

                # Flag placed after subcommand should behave identically.
                self.assertEqual(path_config.main(["set", "archives", "--project", str(proj)]), 0)
                cfg = json.loads((proj / ".agents" / "agy-gm-project.json").read_text(encoding="utf-8"))
                self.assertEqual(cfg["data_root"], "archives")

                self.assertEqual(path_config.main(["--project", str(proj), "reset"]), 0)
                cfg = json.loads((proj / ".agents" / "agy-gm-project.json").read_text(encoding="utf-8"))
                self.assertEqual(cfg["data_root"], "data")
                self.assertEqual(zshrc.read_text(encoding="utf-8"), "# sentinel\n")
            finally:
                for key, val in saved.items():
                    if val is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = val

    def test_project_skill_mode_and_uninstall_preserves_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            proj = tmp_path / "skill-proj"
            self.assertEqual(install_agy.main(["--yes", "--project", str(proj), "--mode", "skill"]), 0)

            skill_dir = proj / ".agents" / "skills" / "gm"
            self.assertTrue((skill_dir / "SKILL.md").is_file())
            self.assertTrue((skill_dir / "scripts" / "paths.py").is_file())

            save_file = proj / "data" / "campaigns" / "kept-camp" / "state.md"
            save_file.parent.mkdir(parents=True, exist_ok=True)
            save_file.write_text("# Kept Campaign\n", encoding="utf-8")

            self.assertEqual(
                install_agy.main(["--uninstall", "--project", str(proj), "--mode", "skill"]),
                0,
            )
            self.assertFalse(skill_dir.exists())
            self.assertFalse((proj / ".agents" / "agy-gm-project.json").exists())
            self.assertTrue(save_file.is_file())


if __name__ == "__main__":
    unittest.main()
