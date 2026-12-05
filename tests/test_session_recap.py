"""
test_session_recap.py — sheet parsing + state-diff for the deterministic recap tool.
Includes D&D 5e and multi-system secondary resource pools (e.g. BRP Sanity).
"""
import pathlib
import sys
import textwrap
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import session_recap as sr  # noqa: E402


SHEET = textwrap.dedent("""\
    # Aldric

    ## Identity
    - **Race:** Human | **Class:** Fighter | **Level:** 3 | **Background:** Soldier

    ## Combat Stats
    - **HP:** 18 / 30 | **Temp HP:** 5
    - **AC:** 16 | **Initiative:** +2 | **Speed:** 30
    - **Hit Dice:** 3d10 (remaining: 1)
    - **Death Saves:** Successes: 1 | Failures: 2
    - **Exhaustion:** 1
    - **Inspiration:** yes
    - **Conditions:** poisoned, prone
    - **Concentration:** Bless

    ## Spell Slots (if applicable)
    | Level | Total | Used |
    |-------|-------|------|
    | 1st | 4 | 2 |
    | 2nd | 2 | 0 |
""")


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.snap = sr.parse_character_sheet(SHEET)

    def test_basic_fields(self):
        self.assertEqual(self.snap["name"], "Aldric")
        self.assertEqual(self.snap["level"], 3)
        self.assertEqual(self.snap["current_hp"], 18)
        self.assertEqual(self.snap["max_hp"], 30)
        self.assertEqual(self.snap["temp_hp"], 5)
        self.assertEqual(self.snap["exhaustion"], 1)
        self.assertTrue(self.snap["inspiration"])

    def test_hit_dice_and_death_saves(self):
        self.assertEqual(self.snap["hit_dice_remaining"], {"d10": 1})
        self.assertEqual(self.snap["death_saves"], {"successes": 1, "failures": 2})

    def test_conditions_and_concentration(self):
        self.assertEqual(set(self.snap["conditions"]), {"poisoned", "prone"})
        self.assertEqual(self.snap["concentration"], "Bless")

    def test_spell_slots_records_only_used(self):
        self.assertEqual(self.snap["spell_slots_expended"], {"1": 2})

    def test_blank_sheet_defaults(self):
        snap = sr.parse_character_sheet("# Mara\n")
        self.assertEqual(snap["name"], "Mara")
        self.assertIsNone(snap["current_hp"])
        self.assertEqual(snap["temp_hp"], 0)
        self.assertEqual(snap["conditions"], [])


class DiffTests(unittest.TestCase):
    def _diff(self, before, after):
        return sr.diff_character(before, after)

    def test_damage_phrase(self):
        b = sr.parse_character_sheet("# Aldric\n## Combat Stats\n- **HP:** 30 / 30\n")
        a = sr.parse_character_sheet("# Aldric\n## Combat Stats\n- **HP:** 18 / 30\n")
        changes = self._diff(b, a)
        summary = sr.render_summary(changes)
        self.assertIn("took 12 damage", summary)
        self.assertIn("30→18 HP", summary)

    def test_condition_and_slot_and_level(self):
        b = sr.parse_character_sheet(
            "# Aldric\n## Combat Stats\n- **HP:** 30 / 30\n"
            "- **Conditions:** none\n"
            "## Spell Slots\n| Level | Total | Used |\n| 1st | 4 | 0 |\n"
        )
        a = sr.parse_character_sheet(
            "# Aldric\n## Identity\n- **Level:** 4\n## Combat Stats\n- **HP:** 30 / 30\n"
            "- **Conditions:** poisoned\n"
            "## Spell Slots\n| Level | Total | Used |\n| 1st | 4 | 2 |\n"
        )
        summary = sr.render_summary(self._diff(b, a))
        self.assertIn("gained Poisoned", summary)
        self.assertIn("spent 2 level 1 slots", summary)
        self.assertIn("levelled up to 4", summary)

    def test_multi_system_secondary_resources_diff(self):
        b = sr.parse_character_sheet("# Nora\n- **HP:** 12 / 12\n- **Sanity:** 65 / 70\n")
        a = sr.parse_character_sheet("# Nora\n- **HP:** 12 / 12\n- **Sanity:** 58 / 70\n")
        summary = sr.render_summary(self._diff(b, a))
        self.assertIn("Sanity 65→58", summary)

    def test_no_change_is_empty(self):
        b = sr.parse_character_sheet(SHEET)
        a = sr.parse_character_sheet(SHEET)
        self.assertEqual(self._diff(b, a), [])
        self.assertEqual(sr.render_summary([]), "")


class PartyTests(unittest.TestCase):
    def test_party_diff_matches_by_name(self):
        before = {"characters": {
            "Aldric": sr.parse_character_sheet("# Aldric\n## Combat Stats\n- **HP:** 30 / 30\n"),
            "Mara": sr.parse_character_sheet("# Mara\n## Combat Stats\n- **HP:** 20 / 20\n"),
        }}
        after = {"characters": {
            "Aldric": sr.parse_character_sheet("# Aldric\n## Combat Stats\n- **HP:** 25 / 30\n"),
            "Mara": sr.parse_character_sheet("# Mara\n## Combat Stats\n- **HP:** 20 / 20\n"),
        }}
        summary = sr.render_summary(sr.diff_party(before, after))
        self.assertIn("Aldric:", summary)
        self.assertNotIn("Mara:", summary)


if __name__ == "__main__":
    unittest.main()


def test_completed_recap_is_preserved_across_loads(tmp_path, monkeypatch):
    import json
    import os
    import sqlite3
    import subprocess
    project = tmp_path / "project"
    (project / ".agents").mkdir(parents=True)
    (project / ".agents/agy-gm-project.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("AGY_GM_WORKSPACE", str(project))
    name = os.fsdecode("雾港".encode("utf-8"))
    campaign = project / "data/campaigns" / name
    party = campaign / "characters"
    party.mkdir(parents=True)
    (campaign / "state.md").write_text("**System Module:** dnd5e", encoding="utf-8")
    sheet = party / "Aldric.md"
    sheet.write_text(SHEET.replace("18 / 30", "30 / 30").replace("poisoned, prone", "none").replace("| 4 | 2 |", "| 4 | 0 |"), encoding="utf-8")
    def run(cmd, *args):
        return subprocess.check_output([sys.executable, "-B", str(REPO / "scripts/gm.py"),
                                        "scripts/session_recap.py", cmd, "--campaign", name, *args])
    assert json.loads(run("diff", "--json"))["changes"] == []
    assert not (campaign / ".recap").exists()
    run("begin")
    run("end")
    run("begin")
    sheet.write_text(SHEET, encoding="utf-8")
    run("begin")  # resuming an interrupted game keeps its opening snapshot
    run("end")
    history = campaign / ".recap/history.sqlite3"
    original = history.read_bytes()
    for _ in range(2):
        summary = json.loads(run("diff", "--json"))["summary"]
        assert all(s in summary for s in ("30→18 HP", "Poisoned", "spent 2 level 1 slots"))
        assert history.read_bytes() == original
    run("end")  # repeat after success
    assert sqlite3.connect(history).execute("SELECT count(*) FROM sessions").fetchone()[0] == 2
    run("begin")
    run("discard")
    assert sqlite3.connect(history).execute("SELECT count(*) FROM sessions").fetchone()[0] == 2


def test_overlapping_conversations_migrate_and_keep_their_own_opening(tmp_path, monkeypatch):
    import json
    import sqlite3
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("AGY_GM_DATA_OVERRIDE", str(tmp_path))
    monkeypatch.delenv("AGY_CONVERSATION_ID", raising=False)
    campaign = tmp_path / "campaigns/table"
    (campaign / "characters").mkdir(parents=True)
    (campaign / "state.md").write_text("game", encoding="utf-8")
    sheet = campaign / "characters/Ada.md"
    def hp(value):
        sheet.write_text(f"# Ada\n- **HP:** {value} / 20\n", encoding="utf-8")
    def run(action, *args):
        return subprocess.check_output([sys.executable, "-B", str(REPO / "scripts/session_recap.py"),
                                        action, "--campaign", "table", *args], text=True, encoding="utf-8")
    def recap(*args):
        return json.loads(run("diff", "--json", *args))["summary"]

    hp(20)
    seed = json.dumps(sr.snapshot_party(campaign))
    history = campaign / ".recap/history.sqlite3"
    history.parent.mkdir()
    with sqlite3.connect(history) as db:
        db.execute("CREATE TABLE sessions(id INTEGER PRIMARY KEY, start TEXT NOT NULL, end TEXT)")
        db.execute("INSERT INTO sessions(start,end) VALUES(?,?)", (seed, seed))
        db.execute("INSERT INTO sessions(start) VALUES(?)", (seed,))
    hp(15)
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(lambda _: run("begin", "--session-id", "A"), range(4)))
    hp(12)
    run("begin", "--session-id", "B")
    hp(9)
    run("end", "--session-id", "B")
    assert "12→9 HP" in recap("--session-id", "B")
    run("begin", "--session-id", "cancel")
    run("discard", "--session-id", "cancel")
    hp(3)
    with ThreadPoolExecutor(max_workers=3) as workers:
        list(workers.map(lambda _: run("end", "--session-id", "A"), range(3)))
    assert "15→3 HP" in recap("--session-id", "A")
    assert "12→9 HP" in recap("--session-id", "B")
    assert "15→3 HP" in recap("--latest")
    assert not recap("--session-id", "cancel")
    with sqlite3.connect(history) as db:
        assert db.execute("SELECT count(*) FROM sessions WHERE owner='A'").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM sessions WHERE owner='' AND end IS NULL").fetchone() == (1,)

    manual = run("begin", "--new-session").strip()
    assert manual
    monkeypatch.setenv("AGY_CONVERSATION_ID", manual)
    hp(1)
    run("end")
    assert "3→1 HP" in recap()
