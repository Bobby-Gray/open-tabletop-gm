"""Effect modifiers (`--mod`/`--on`), exhaustion/rest bookkeeping, death saves, and 5e mastery."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

tracker = _load("tracker_fx_test", SCRIPTS / "tracker.py")
dice = _load("dice_fx_test", SCRIPTS / "dice.py")
combat = _load("combat_fx_test", SCRIPTS / "combat.py")


def faces(*values):
    seq = iter(values)
    return mock.patch("secrets.randbelow", lambda n: next(seq) - 1)


class TrackerModifiersAndRestTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"AGY_GM_DATA_OVERRIDE": self.td.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_effect_modifiers_filter_by_roll_type(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            tracker.cmd_effect("c", "start", "Mara", "Bless", "10r", is_conc=True,
                               mod="+1d4", on="attack,save")
        self.assertEqual(tracker.active_modifiers("c", "Mara", "attack"), [("Bless", "+1d4")])
        self.assertEqual(tracker.active_modifiers("c", "Mara", "save"), [("Bless", "+1d4")])
        self.assertEqual(tracker.active_modifiers("c", "Mara", "check"), [])

    def test_calendar_rest_spends_time_once_and_applies_edition_conditions(self):
        camp = pathlib.Path(self.td.name) / "campaigns" / "c"
        camp.mkdir(parents=True)
        state_file = camp / "state.md"
        run = lambda *args: subprocess.run([sys.executable, "-B", str(SCRIPTS / args[0]), *args[1:]],
                                           capture_output=True, text=True, encoding="utf-8", check=True)
        state_file.write_text("**System Module:** dnd5e\n**System Version:** 2024", encoding="utf-8")
        run("calendar.py", "-c", "c", "init")
        for _ in range(2):
            run("tracker.py", "-c", "c", "condition", "add", "Mara", "exhausted")
        run("tracker.py", "-c", "c", "effect", "start", "Mara", "Ward", "10h")
        check = run("dice.py", "d20", "--vs", "check", "--effects", "Mara", "-c", "c")
        self.assertIn("Exhaustion -4", check.stdout)
        party = '[{"name":"Mara","hp":10,"dex_mod":2}]'
        with faces(16):
            ordered = combat.initiative_order([{"name": "Mara", "hp": 10, "dex_mod": 2}], campaign="c")
        self.assertEqual(ordered[0]["initiative"], 14)
        self.assertIn("Exhaustion(-4)", run("combat.py", "init", party, "-c", "c").stdout)
        run("calendar.py", "-c", "c", "rest", "long")
        ent = tracker._load("c")["mara"]
        self.assertEqual((ent["exhaustion"], ent["effects"][0]["remaining_minutes"]), (1, 120))
        state_file.write_text("**System Module:** dnd5e\n**System Version:** 2014", encoding="utf-8")
        self.assertEqual(tracker.active_modifiers("c", "Mara", "check"), [("Exhaustion", "disadvantage")])
        with faces(18, 5):
            ordered = combat.initiative_order([{"name": "Mara", "hp": 10, "dex_mod": 2}], campaign="c")
        self.assertEqual(ordered[0]["initiative"], 7)
        self.assertTrue(ordered[0]["initiative_disadvantage"])
        run("calendar.py", "-c", "c", "rest", "long", "--unfed", "Mara")
        self.assertEqual(tracker._load("c")["mara"]["exhaustion"], 1)
        state_file.write_text("**System Module:** brp", encoding="utf-8")
        self.assertEqual(tracker.active_modifiers("c", "Mara", "check"), [])
        run("calendar.py", "-c", "c", "rest", "long")
        self.assertEqual(tracker._load("c")["mara"]["exhaustion"], 1)

    def test_exhaustion_stacks_and_recovers_on_long_rest(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            tracker.cmd_condition("c", "Aldric", "add", "exhausted")
            tracker.cmd_condition("c", "Aldric", "add", "exhausted")
            tracker.cmd_condition("c", "Aldric", "add", "petrified")
            tracker.cmd_condition("c", "Aldric", "add", "prone")
            tracker.cmd_clear("c")
        ent = tracker._load("c")["aldric"]
        self.assertEqual(ent["exhaustion"], 2)
        self.assertEqual(set(ent["conditions"]), {"exhausted", "petrified"})
        with contextlib.redirect_stdout(buf):
            tracker.cmd_rest("c", "long")
        ent = tracker._load("c")["aldric"]
        self.assertEqual(ent["exhaustion"], 1)


class DiceAndCombatEffectsTests(unittest.TestCase):
    def test_death_save_verdict_5e(self):
        out_20 = io.StringIO()
        with faces(20), contextlib.redirect_stdout(out_20):
            dice.run("d20", vs="death", system="dnd5e")
        self.assertIn("regains 1 HP", out_20.getvalue())

        out_1 = io.StringIO()
        with faces(1), contextlib.redirect_stdout(out_1):
            dice.run("d20", vs="death", system="dnd5e")
        self.assertIn("TWO failures", out_1.getvalue())

    def test_effects_cli_applies_to_dice_and_combat(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, AGY_GM_CAMPAIGN_ROOT=td)
            (pathlib.Path(td) / "campaigns" / "fx").mkdir(parents=True)
            subprocess.run(
                [sys.executable, str(SCRIPTS / "tracker.py"), "-c", "fx",
                 "effect", "start", "Mara", "Bless", "10r", "conc",
                 "--mod", "+1d4", "--on", "attack,save"],
                env=env, capture_output=True, encoding="utf-8", check=True,
            )
            r_save = subprocess.run(
                [sys.executable, str(SCRIPTS / "dice.py"), "d20+5",
                 "--vs", "save", "--effects", "Mara", "-c", "fx"],
                env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_save.returncode, 0, r_save.stderr)
            self.assertIn("Bless +1d4", r_save.stdout)

            r_atk = subprocess.run(
                [sys.executable, str(SCRIPTS / "combat.py"), "attack",
                 "--atk", "4", "--ac", "15", "--dmg", "1d8+2",
                 "--effects", "Mara", "-c", "fx"],
                env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_atk.returncode, 0, r_atk.stderr)
            self.assertIn("Bless +1d4", r_atk.stdout)

    def test_cleave_rolls_a_new_attack_and_only_keeps_negative_ability_damage(self):
        for modifier, base, expected in ((3, "1d8+3", 5), (-2, "1d8-2", 3)):
            with self.subTest(modifier=modifier), faces(11, 4, 12, 5):
                result = combat.attack("dnd5e", 4, 10, base, mastery="cleave", ruleset="2024",
                                       ability_mod=modifier, cleave_ac=10)
            second = result.split("Cleave (second target, used this turn):")[1]
            self.assertIn("d20(12)", second)
            self.assertIn(f"= {expected} ", second)
        with faces(11, 4):
            used = combat.attack("dnd5e", 4, 10, "1d8+3", mastery="cleave", ruleset="2024",
                                 ability_mod=3, cleave_ac=10, cleave_used=True)
        self.assertIn("already used", used)
        with self.assertRaises(combat.CombatError):
            combat.attack("dnd5e", 4, 10, "1d8+3", mastery="cleave", ruleset="2014")

    def test_percentile_rolls_under_in_brp(self):
        for face, verdict in ((40, "SUCCESS"), (41, "FAILURE")):
            with faces(face), contextlib.redirect_stdout(io.StringIO()) as out:
                dice.run("d100", vs="check", dc=40, system="brp")
            self.assertIn(verdict, out.getvalue())

    def test_topple_uses_targets_con_save_and_pf2e_rejects_mastery(self):
        with faces(10):
            out = combat.apply_mastery("topple", True, ability_mod=4, prof=3, target_save=-1)
        self.assertEqual(out["save_dc"], 15)
        self.assertEqual(out["save_total"], 9)
        self.assertFalse(out["save_passed"])

        with self.assertRaises(combat.CombatError):
            combat.attack("pf2e", 7, 16, "1d8+4", mastery="topple")


if __name__ == "__main__":
    unittest.main()


def test_concentration_follows_caster_across_targets_and_real_rolls(tmp_path, monkeypatch):
    monkeypatch.setenv("AGY_GM_DATA_OVERRIDE", str(tmp_path))
    campaign = tmp_path / "campaigns/table"
    campaign.mkdir(parents=True)
    (campaign / "state.md").write_text("**System Module:** dnd5e\n", encoding="utf-8")
    def run(script, *args):
        return subprocess.check_output([sys.executable, "-B", str(SCRIPTS / script), *args],
                                       text=True, encoding="utf-8")
    def mark(*args):
        return run("tracker.py", "-c", "table", *args)
    def rolled(name, mode):
        if mode == "save":
            return run("dice.py", "d20", "--vs", "save", "--effects", name, "-c", "table")
        return run("combat.py", "attack", "--atk", "4", "--ac", "15", "--dmg", "1d8",
                   "--effects", name, "-c", "table")

    for target in ("Ava", "Bo"):
        mark("effect", "start", target, "Bane", "1m", "conc", "--source", "Cleric",
             "--mod", "-1d4", "--on", "attack,save")
    mark("effect", "start", "Bo", "Bane", "2m", "conc", "--source", "Other",
         "--mod=-1d4", "--on", "attack,save")
    for mode in ("save", "attack"):
        assert "Bane -1d4" in rolled("Ava", mode)
    mark("concentrate", "Cleric", "Shield")
    assert "Bane" not in rolled("Ava", "save")
    assert "Bane -1d4" in rolled("Bo", "attack")
    mark("effect", "start", "Ava", "Boon", "1r", "conc", "--source", "Cleric",
         "--mod", "+2", "--on", "save")
    mark("effect", "round", "1")
    assert "Boon" not in rolled("Ava", "save")
    assert tracker._load("table")["cleric"]["concentration"] is None
    mark("concentrate", "Other", "break")
    assert "Bane" not in rolled("Bo", "save")
