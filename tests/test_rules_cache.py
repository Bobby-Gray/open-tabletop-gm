"""Offline D&D builds and edition-specific consumers, using synthetic source records."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DND = ROOT / "systems" / "dnd5e"
sys.path.insert(0, str(DND))
import build_srd as builder
import srd_cache
import sync_srd


class RulesCacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = mock.patch.dict(os.environ, {"AGY_GM_DATA_OVERRIDE": str(self.root),
                                           "PYTHONDONTWRITEBYTECODE": "1"})
        self.addCleanup(env.stop)
        env.start()

    def build(self, ruleset, *, spells=True, partial=False):
        roster = builder.BITS_FILES_2024 if ruleset == "2024" else builder.BITS_FILES_2014
        data = {key: [{"name": "Fixture " + key}] for key in roster}
        spell = {"name": "Beacon", "description": "Fixture spell " + ruleset}
        data["equipment"] = [{"index": "chain-mail", "name": "Chain Mail",
                              "ac": "AC 16" if ruleset == "2014" else "AC 17"}]
        if ruleset == "2014":
            data["spells"] = [spell]
        with mock.patch.object(builder, "_build_5ebits", return_value=(data, [])), \
                mock.patch.object(builder, "_foundry_files", return_value={}), \
                mock.patch.object(builder, "_build_fvtt", return_value=[{"name": "Fixture feature"}]), \
                mock.patch.object(builder, "_build_fvtt_spells_2024", return_value=[spell] if spells else []), \
                mock.patch.object(builder, "_latest_sha", return_value="fixture"), contextlib.redirect_stdout(io.StringIO()):
            builder.cmd_build(partial, ruleset)

    def cli(self, script, *args):
        return subprocess.run([sys.executable, "-B", str(DND / script), *args], capture_output=True,
                              text=True, encoding="utf-8", cwd=self.root)

    def campaign(self, edition):
        name = "campaign" + edition
        camp = self.root / "campaigns" / name
        camp.mkdir(parents=True, exist_ok=True)
        (camp / "state.md").write_text(f"**System Module:** dnd5e\n**System Version:** {edition}\n",
                                        encoding="utf-8")
        return name

    def check_consumers(self, ruleset):
        name = self.campaign(ruleset)
        result = self.cli("lookup.py", "spell", "Beacon", "-c", name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Fixture spell " + ruleset, result.stdout)
        result = self.cli("character.py", "calc", "--armor", "chain-mail", "-c", name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Armor Class: 16" if ruleset == "2014" else "Armor Class: 17", result.stdout)
        result = self.cli("build_srd.py", "--ensure", "--campaign", name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ready:", result.stdout)

    def test_2014_only(self):
        self.build("2014")
        self.check_consumers("2014")
        self.assertFalse(srd_cache.dataset_path("2024", for_write=True).exists())

    def test_2024_only_then_both(self):
        self.build("2024")
        self.check_consumers("2024")
        self.build("2014")
        self.check_consumers("2014")
        self.check_consumers("2024")

    def test_failed_source_and_partial_build_keep_last_complete_cache(self):
        self.build("2024")
        cache = srd_cache.dataset_path("2024")
        before = cache.read_bytes()
        with self.assertRaisesRegex(builder.SourceUnavailable, "spells"):
            self.build("2024", spells=False)
        self.build("2024", partial=True)
        partial = json.loads(cache.with_suffix(".partial.json").read_text(encoding="utf-8"))
        self.assertEqual(partial["_meta"]["missing_categories"], ["features", "spells"])
        self.assertEqual(cache.read_bytes(), before)
        self.check_consumers("2024")

    @unittest.skipUnless(importlib.util.find_spec("flask") and importlib.util.find_spec("flask_cors"),
                         "display dependencies unavailable")
    def test_display_route_follows_campaign_switch(self):
        for edition in ("2014", "2024"):
            self.build(edition)
            self.campaign(edition)
        spec = importlib.util.spec_from_file_location("display_rules_test", ROOT / "display" / "gm-display-app.py")
        display = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {"AGY_GM_RUNTIME_DIR": str(self.root / "display-runtime")}):
            spec.loader.exec_module(display)
            client = display.app.test_client()
            for edition in ("2014", "2024", "2014"):
                client.post("/chunk", json={"campaign": "campaign" + edition})
                result = client.get("/srd-lookup", query_string={"category": "spell", "name": "Beacon"})
                self.assertEqual(result.status_code, 200, result.data)
                self.assertEqual(result.json["ruleset"], edition)
                self.assertIn("Fixture spell " + edition, result.json["text"])

    def test_first_failed_build_gives_recovery_command_and_publishes_nothing(self):
        with mock.patch("sys.argv", ["build_srd.py", "--ensure", "--ruleset", "2024"]), \
                mock.patch.object(builder, "cmd_build", side_effect=builder.SourceUnavailable("offline")), \
                contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            builder.main()
        self.assertIn("build_srd.py --ruleset 2024", err.getvalue())
        self.assertFalse(srd_cache.dataset_path("2024", for_write=True).exists())
        result = self.cli("character.py", "calc", "--armor", "chain-mail", "--ruleset", "2024")
        self.assertEqual(result.returncode, 2)
        self.assertIn("build_srd.py --ruleset 2024", result.stderr)

    def test_sync_compares_full_verified_commit_ids(self):
        upstream = "1234567890ab" + "d" * 28
        cache = srd_cache.dataset_path("2024", for_write=True)
        correct = {"sha": upstream}
        for stored in (correct, {"sha": upstream[:12] + "0" * 28}, {"sha": upstream[:12]},
                       {"sha": upstream[0]}, {"sha": "x" * 40}, {"sha": 17}, {}, None):
            with self.subTest(stored=stored):
                srd_cache.atomic_json(cache, {"_meta": {"sources": {"5e-bits": stored,
                                                                     "foundryvtt": correct}}})
                with mock.patch("sys.argv", ["sync_srd.py", "--check", "--ruleset", "2024"]), \
                        mock.patch.object(sync_srd, "_latest_sha", return_value=upstream), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    sync_srd.main()
                self.assertEqual(out.getvalue().splitlines()[-1], "Up to date. No rebuild needed."
                                 if stored == correct else "Stale.")
