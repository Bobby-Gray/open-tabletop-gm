"""An award that never happened has to be findable.

WHY
===
XP is awarded when the GM remembers to run `xp.py award`. When a fight resolved
and nobody ran it, nothing was written, nothing was raised, and the only way it
surfaced was a player noticing weeks later that their total had not moved — by
which point the encounters that should have fed it are unreconstructable.

The award also left no trace beyond a number on a sheet, so there was nothing to
compare a sheet against. The ledger is that record. `xp.py check` reconciles it.

WHAT THIS IS NOT
================
It does not fill gaps automatically. Doing that needs to know which encounters
happened, and nothing in the campaign format records that yet — `## Active
Combat` is free prose. Inventing a structured encounter id would change the
state format for every existing campaign, which is a decision to take
deliberately rather than as a side effect of a bug fix.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("xp", ROOT / "systems" / "dnd5e" / "xp.py")
xp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(xp)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self._d.name) / "campaigns"
        self.env = mock.patch.dict(os.environ, {"AGY_GM_DATA_OVERRIDE": self._d.name})
        self.env.start()
        (self.base / "c" / "characters").mkdir(parents=True)

    def tearDown(self):
        self.env.stop()
        self._d.cleanup()

    def _rows(self):
        return xp._read_ledger("c")

    def test_an_award_is_recorded_with_what_it_landed_on(self):
        xp._record_award("c", [{"name": "Aldric", "awarded": 150,
                                "total_after": 1050}], note="medium combat")
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["character"], "Aldric")
        self.assertEqual(rows[0]["awarded"], 150)
        self.assertEqual(rows[0]["total_after"], 1050)
        self.assertIn("at", rows[0])

    def test_the_ledger_appends_rather_than_replaces(self):
        xp._record_award("c", [{"name": "A", "awarded": 10, "total_after": 10}], note="x")
        xp._record_award("c", [{"name": "A", "awarded": 10, "total_after": 20}], note="x")
        self.assertEqual(len(self._rows()), 2)

    def test_a_torn_line_does_not_lose_the_rest_of_the_ledger(self):
        xp._record_award("c", [{"name": "A", "awarded": 10, "total_after": 10}], note="x")
        p = xp._ledger_path("c")
        p.write_text(p.read_text(encoding="utf-8") + "{not json\n"
                     + json.dumps({"character": "B", "awarded": 5,
                                   "total_after": 5}) + "\n", encoding="utf-8")
        chars = {r["character"] for r in self._rows()}
        self.assertEqual(chars, {"A", "B"})

    def test_a_ledger_write_failure_never_costs_the_award(self):
        """The XP is already on the sheet by the time this runs."""
        os.environ["AGY_GM_DATA_OVERRIDE"] = str(self.base / "file")
        (self.base / "file").touch()
        try:
            xp._record_award("c", [{"name": "A", "awarded": 1,
                                    "total_after": 1}], note="x")
        except Exception as e:                     # noqa: BLE001
            self.fail(f"ledger write raised: {e}")

    def test_no_ledger_is_reported_rather_than_treated_as_clean(self):
        """An absent ledger and a reconciled one are different answers."""
        rows = xp._read_ledger("never-awarded")
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()


def test_monster_awards_and_ledger_use_raw_xp_in_both_editions(tmp_path, monkeypatch):
    import subprocess
    import sys
    monkeypatch.setenv("AGY_GM_DATA_OVERRIDE", str(tmp_path))
    campaign = tmp_path / "campaigns/party"
    sheets = campaign / "characters"
    sheets.mkdir(parents=True)
    names = ["Al", "Bo Lin"]
    def run(*args):
        return subprocess.check_output([sys.executable, "-B", str(ROOT / "systems/dnd5e/xp.py"),
                                        *args], text=True, encoding="utf-8")
    for version, difficulty in (("2014", "DEADLY"), ("2024", "MODERATE")):
        (campaign / "state.md").write_text(f"**System Module:** dnd5e\n**System Version:** {version}", encoding="utf-8")
        for name, level in zip(names, (1, 3)):
            (sheets / (name.lower().replace(" ", "_") + ".md")).write_text(f"# {name}\n**Level:** {level}\n**XP:** 40 / 3000\n", encoding="utf-8")
        args = ("-c", "party", "--characters", "Al,Bo Lin", "--monsters", "Wolf:1/4:5")
        preview = run("calc", *args)
        award = run("award", *args)
        for out in (preview, award):
            assert f"Difficulty: {difficulty}" in out and "Per player: 125 XP" in out
            if version == "2014":
                assert "Adjusted 625" in out
            else:
                assert "low 200" in out and "moderate 300" in out
        assert all("**XP:** 165 / " in p.read_text(encoding="utf-8") for p in sheets.glob("*.md"))
        rows = xp._read_ledger("party")[-2:]
        assert all(row["awarded"] == 125 and row["total_after"] == 165 for row in rows)
        assert "Every recorded award" in run("check", "--campaign", "party")
    assert "Per player: 150 XP" in run("calc", "--ruleset", "2024", "--level", "3", "--difficulty", "low")
    assert "Difficulty: ABOVE HIGH" in run("calc", "--ruleset", "2024", "--level", "1", "--players", "1",
                                          "--monsters", "Dragon:10")


def test_installed_rename_preserves_live_effects_and_historical_awards(tmp_path, monkeypatch):
    import subprocess
    import sys
    from tests.install_environment import offline_packages
    project = tmp_path / "Game Space"
    project.mkdir()
    with offline_packages():
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/install_agy.py"),
                        "--yes", "--project", str(project)], check=True, capture_output=True)
    launcher = project / ".agents/plugins/agy-tabletop-gm/scripts/gm.py"
    monkeypatch.setenv("AGY_GM_WORKSPACE", str(project))
    campaign = project / "data/campaigns/harbor"
    cards = campaign / "characters"
    cards.mkdir(parents=True)
    sheet = cards / "kai.md"
    sheet.write_text("# Kai Wen\n**XP:** 0 / 300\n**Level:** 1\n", encoding="utf-8")
    (campaign / "state.md").write_text("**System Module:** dnd5e", encoding="utf-8")
    def run(tool, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", str(launcher), tool, *args],
                                capture_output=True, text=True, encoding="utf-8")
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result.stdout if ok else result.stderr
    def track(*args):
        return run("scripts/tracker.py", "-c", "harbor", *args)
    def rename(old, new, ok=True):
        return run("scripts/npc_rename.py", "--campaign", "harbor", "--type", "pc",
                   "--old", old, "--new", new, "--yes", ok=ok)
    def award(name):
        return run("systems/dnd5e/xp.py", "award", "-c", "harbor", "--characters", name,
                   "--monsters", "Wolf:1/4")

    run("scripts/name_registry.py", "sync", "--campaign", "harbor")
    award("Kai Wen")
    track("effect", "start", "Kai Wen", "Ward", "2h")
    track("effect", "start", "Ada", "Bless", "1m", "conc", "--source", "Kai Wen",
          "--mod", "+1d4", "--on", "save")
    original = sheet.read_bytes()
    assert "already uses" in rename("Kai Wen", "Ada", ok=False)
    assert sheet.read_bytes() == original and not list(campaign.parent.glob("*.backup-*"))

    rename("Kai Wen", "Ming Lin")
    assert "Ward" in track("status", "Ming Lin")
    assert not track("status", "Kai Wen").strip()
    assert "Bless +1d4" in run("scripts/dice.py", "d20", "--vs", "save", "--effects", "Ada", "-c", "harbor")
    rename("Ming Lin", "沈秋")
    track("concentrate", "沈秋", "break")
    assert "Bless" not in run("scripts/dice.py", "d20", "--vs", "save", "--effects", "Ada", "-c", "harbor")
    award("沈秋")
    rows = [json.loads(line) for line in (campaign / "xp-ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(x["character"], x["total_after"]) for x in rows] == [("Kai Wen", 50), ("沈秋", 100)]
    result = run("systems/dnd5e/xp.py", "check", "--campaign", "harbor")
    assert "沈秋" in result and "matches" in result and "Kai Wen" not in result
    run("scripts/name_registry.py", "retire", "--name", "沈秋", "--campaign", "harbor")
    assert "matches" in run("systems/dnd5e/xp.py", "check", "--campaign", "harbor")
