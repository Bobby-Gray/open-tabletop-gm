"""Tests for Antigravity native plugin structure, progressive loading & installer."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.install_environment import offline_packages

ROOT = pathlib.Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install_agy.py"

SKILL_CHAR_LIMIT = 8500


class AgyPluginLayoutTests(unittest.TestCase):
    def test_plugin_manifest_and_logo_valid(self):
        manifest_path = ROOT / "plugin.json"
        self.assertTrue(manifest_path.is_file(), "plugin.json missing at repo root")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest.get("name"), "agy-tabletop-gm")
        self.assertTrue(manifest.get("description"))
        self.assertIsInstance(manifest.get("author"), dict)
        self.assertTrue(manifest["author"].get("name"))

        logo_rel = manifest.get("logo", "")
        self.assertTrue(logo_rel, "plugin.json missing logo")
        logo_path = ROOT / logo_rel
        self.assertTrue(logo_path.is_file(), f"logo missing: {logo_path}")
        raw = logo_path.read_bytes()
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"), "logo is not a valid PNG")

    def test_skill_frontmatter_and_l1_size_budget(self):
        skill_path = ROOT / "skills" / "gm" / "SKILL.md"
        self.assertTrue(skill_path.is_file(), "skills/gm/SKILL.md missing")
        text = skill_path.read_text(encoding="utf-8")
        self.assertLessEqual(
            len(text),
            SKILL_CHAR_LIMIT,
            f"L1 SKILL.md exceeded {SKILL_CHAR_LIMIT} chars ({len(text)})",
        )
        self.assertTrue(text.startswith("---\n"), "SKILL.md missing YAML frontmatter")
        fm_end = text.index("\n---\n", 4)
        frontmatter = text[4:fm_end]
        self.assertIn("name: gm", frontmatter)
        self.assertIn("description:", frontmatter)
        self.assertIn("Gemini 4", text)
        self.assertIn("Hydrogen", text)
        self.assertIn("Neon", text)
        self.assertIn("Carbon", text)

    def test_l2_l3_progressive_references_exist(self):
        expected = (
            ROOT / "skills" / "gm" / "references" / "gm-core.md",
            ROOT / "skills" / "gm" / "references" / "commands-procedures.md",
            ROOT / "skills" / "gm" / "references" / "companions.md",
            ROOT / "scripts" / "startup.md",
            ROOT / "scripts" / "combat.md",
            ROOT / "scripts" / "general.md",
            ROOT / "scripts" / "character.md",
            ROOT / "systems" / "dnd5e" / "system.md",
            ROOT / "systems" / "pf2e" / "system.md",
            ROOT / "systems" / "brp" / "system.md",
            ROOT / "systems" / "cwn" / "system.md",
            ROOT / "docs" / "AGY-GUIDE.md",
        )
        for path in expected:
            self.assertTrue(path.is_file(), f"Missing progressive ref/system file: {path}")

    def test_legacy_opencode_and_root_skills_retired(self):
        retired = (
            ROOT / "docs" / "LLM-GUIDE.md",
            ROOT / "docs" / "model-configs",
            ROOT / "probe",
            ROOT / "SKILL.md",
            ROOT / "SKILL-commands.md",
            ROOT / "SKILL-branches.md",
            ROOT / "SKILL-scripts.md",
        )
        for path in retired:
            self.assertFalse(path.exists(), f"Legacy path still present: {path}")

    @unittest.skipUnless(shutil.which("agy"), "agy CLI not available on PATH")
    def test_agy_plugin_validate_strict(self):
        proc = subprocess.run(
            ["agy", "plugin", "validate", str(ROOT), "--strict"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"agy plugin validate --strict failed:\n{proc.stdout}\n{proc.stderr}",
        )


class InstallAgyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        packages = offline_packages()
        packages.__enter__()
        cls.addClassCleanup(packages.__exit__, None, None, None)

    def _run(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        return subprocess.run(
            [sys.executable, str(INSTALLER), "--yes", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=merged_env,
            check=False,
        )

    def test_plugin_link_doctor_and_uninstall_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_root = pathlib.Path(tmp) / "agy-home"
            env = {
                "AGY_GM_CAMPAIGN_ROOT": str(pathlib.Path(tmp) / "campaigns"),
                "AGY_GM_RUNTIME_DIR": str(pathlib.Path(tmp) / "runtime"),
            }
            res = self._run("--mode", "plugin", "--link", "--target-root", str(target_root), env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            dest = target_root / "plugins" / "agy-tabletop-gm"
            self.assertTrue(dest.is_symlink())
            self.assertEqual(dest.resolve(), ROOT.resolve())

            doc = self._run("--doctor", "--target-root", str(target_root), env=env)
            self.assertEqual(doc.returncode, 0, doc.stderr)
            self.assertIn("Doctor:      OK", doc.stdout)
            self.assertIn("Installed:   plugin symlink", doc.stdout)

            un = self._run("--mode", "plugin", "--uninstall", "--target-root", str(target_root), env=env)
            self.assertEqual(un.returncode, 0, un.stderr)
            self.assertFalse(dest.exists() or dest.is_symlink())
            self.assertTrue((ROOT / "plugin.json").is_file(), "Repo files must remain intact")

    def test_plugin_copy_and_uninstall_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_root = pathlib.Path(tmp) / "agy-home"
            env = {
                "AGY_GM_CAMPAIGN_ROOT": str(pathlib.Path(tmp) / "campaigns"),
                "AGY_GM_RUNTIME_DIR": str(pathlib.Path(tmp) / "runtime"),
            }
            res = self._run("--mode", "plugin", "--copy", "--target-root", str(target_root), env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            dest = target_root / "plugins" / "agy-tabletop-gm"
            self.assertTrue(dest.is_dir() and not dest.is_symlink())
            self.assertTrue((dest / "plugin.json").is_file())
            self.assertTrue((dest / "skills" / "gm" / "SKILL.md").is_file())
            self.assertTrue((dest / "scripts" / "paths.py").is_file())

            doc = self._run("--doctor", "--target-root", str(target_root), env=env)
            self.assertEqual(doc.returncode, 0, doc.stderr)
            self.assertIn("Installed:   plugin copy", doc.stdout)

            un = self._run("--mode", "plugin", "--uninstall", "--target-root", str(target_root), env=env)
            self.assertEqual(un.returncode, 0, un.stderr)
            self.assertFalse(dest.exists())

    def test_skill_link_and_copy_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_root = pathlib.Path(tmp) / "agy-home"
            env = {
                "AGY_GM_CAMPAIGN_ROOT": str(pathlib.Path(tmp) / "campaigns"),
                "AGY_GM_RUNTIME_DIR": str(pathlib.Path(tmp) / "runtime"),
            }
            res = self._run("--mode", "skill", "--link", "--target-root", str(target_root), env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            dest = target_root / "skills" / "gm"
            self.assertTrue(dest.is_symlink())
            self.assertEqual(dest.resolve(), (ROOT / "skills" / "gm").resolve())

            un = self._run("--mode", "skill", "--uninstall", "--target-root", str(target_root), env=env)
            self.assertEqual(un.returncode, 0, un.stderr)
            self.assertFalse(dest.exists() or dest.is_symlink())

            res_copy = self._run("--mode", "skill", "--copy", "--target-root", str(target_root), env=env)
            self.assertEqual(res_copy.returncode, 0, res_copy.stderr)
            self.assertTrue((dest / "SKILL.md").is_file())
            self.assertTrue((dest / "references" / "gm-core.md").is_file())
            self.assertTrue((dest / "scripts" / "paths.py").is_file())

            paths_proc = subprocess.run(
                [sys.executable, str(dest / "scripts" / "paths.py"), "skill-root"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(pathlib.Path(paths_proc.stdout.strip()).resolve(), dest.resolve())

            doc = self._run("--doctor", "--target-root", str(target_root), env=env)
            self.assertEqual(doc.returncode, 0, doc.stderr)
            self.assertIn("Installed:   skill copy", doc.stdout)

            un_copy = self._run("--mode", "skill", "--uninstall", "--target-root", str(target_root), env=env)
            self.assertEqual(un_copy.returncode, 0, un_copy.stderr)
            self.assertFalse(dest.exists())

    def test_doctor_detects_broken_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_root = pathlib.Path(tmp) / "agy-home"
            env = {
                "AGY_GM_CAMPAIGN_ROOT": str(pathlib.Path(tmp) / "campaigns"),
                "AGY_GM_RUNTIME_DIR": str(pathlib.Path(tmp) / "runtime"),
            }
            broken = target_root / "skills" / "gm"
            broken.parent.mkdir(parents=True, exist_ok=True)
            broken.symlink_to(pathlib.Path(tmp) / "does-not-exist", target_is_directory=True)
            doc = self._run("--doctor", "--target-root", str(target_root), env=env)
            self.assertNotEqual(doc.returncode, 0)
            self.assertIn("Broken skill symlink", doc.stderr)

    def test_in_place_checkout_is_never_deleted(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("install_agy_mod", INSTALLER.with_name("plugin_install.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            target_root = pathlib.Path(tmp) / "agy-home"
            fake_root = target_root / "plugins" / "agy-tabletop-gm"
            (fake_root / "skills" / "gm").mkdir(parents=True)
            marker = fake_root / "plugin.json"
            marker.write_text('{"name":"agy-tabletop-gm","version":"1.0.0"}', encoding="utf-8")

            orig_root = mod.PLUGIN_ROOT
            mod.PLUGIN_ROOT = fake_root
            try:
                rc_link = mod.main(["--mode", "plugin", "--link", "--target-root", str(target_root)])
                self.assertEqual(rc_link, 0)
                self.assertTrue(marker.is_file())

                rc_copy = mod.main(["--mode", "plugin", "--copy", "--target-root", str(target_root)])
                self.assertNotEqual(rc_copy, 0)
                self.assertTrue(marker.is_file())

                rc_un = mod.main(["--mode", "plugin", "--uninstall", "--target-root", str(target_root)])
                self.assertNotEqual(rc_un, 0)
                self.assertTrue(marker.is_file())
            finally:
                mod.PLUGIN_ROOT = orig_root


if __name__ == "__main__":
    unittest.main()
