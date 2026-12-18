"""Fights end, the fallen stay down, and the record keeps up with play.

WHY
===
Each rule below covers a way a campaign drifts while every script works:

  * a fight nobody closed stays in `## Active Combat`, so round effects keep
    ticking and a stale turn order follows the party into later scenes;
  * a creature taken out comes back for the next fight at full health;
  * a character who is down gets an action resolved for them;
  * a fresh enemy group arrives on the first beat after every fight;
  * a blow lands in the prose with no damage roll, or HP reaches only the
    display, so the character sheet is wrong until `/gm save`;
  * a job an NPC hands out mid-session never reaches the quest list, and a
    finished one stays active until `/gm save`;
  * an NPC's face is described differently the second time;
  * a new character has no thread into the world the story can pull on;
  * levelling up brings a character at 0 HP back to full.

These are prose the model follows, so the guard is on the prose, and on the
template sections the prose writes to: an instruction to write to a section
the template never creates is one the model has to improvise. The dnd5e
level-up arithmetic is checked on the script itself.
"""
from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DND5E = ROOT / "systems" / "dnd5e" / "character.py"

_spec = importlib.util.spec_from_file_location("dnd5e_character_levelup", DND5E)
character = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(character)


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find("\n## ", start + len(heading))
    return text[start: nxt if nxt != -1 else len(text)]


class CombatRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skill = _read("SKILL.md")
        branches = _read("SKILL-branches.md")
        cls.start = _section(branches, "## `/gm combat start`")
        cls.turn = _section(branches, "## COMBAT — Turn")
        cls.end = _section(branches, "## COMBAT — End")

    def test_the_turn_checks_the_readied_line_before_a_hit_lands(self):
        self.assertIn("check the `Readied:` line in `## Active Combat`", self.turn)

    def test_dnd5e_gives_each_reactions_numbers(self):
        dnd = (ROOT / "systems" / "dnd5e" / "system.md").read_text(encoding="utf-8")
        table = dnd[dnd.index("## Reactions"):dnd.index("## Death Saves")]
        self.assertIn("one reaction per round", table)
        for name, number in (("Shield", "AC +5"), ("Counterspell", "DC 10 + the spell's level"),
                             ("Hellish Rebuke", "2d10 fire"), ("Uncanny Dodge", "halved"),
                             ("Deflect Attacks", "1d10 + DEX modifier + Monk level"),
                             ("Feather Fall", "no falling damage"), ("Slow Fall", "5 × Monk level")):
            self.assertIn(name, table)
            self.assertIn(number, table)
        self.assertIn("2014: a spell of the slot's level or lower fails", table)
        self.assertIn("2024: the caster makes a CON save", table)

    def test_a_quiet_fight_is_closed(self):
        self.assertIn("A fight ends when it is over", self.skill)
        self.assertIn("two rounds or three turns have passed with no attack", self.turn)
        self.assertIn("or the fight went quiet", self.end)

    def test_the_fallen_are_recorded_and_left_out(self):
        self.assertIn("The fallen stay down", self.skill)
        self.assertIn("`Fallen:` line", self.start)
        self.assertIn("`Fallen:` line", self.turn)

    def test_a_character_who_is_down_does_not_act(self):
        self.assertIn("A character who is down does not act", self.skill)

    def test_the_aftermath_gets_room(self):
        self.assertIn("Give the aftermath room", self.skill)

    def test_hp_reaches_the_sheet_without_the_display(self):
        self.assertIn("A hit you narrate is a hit you rolled, and written", self.skill)
        self.assertIn("Write every HP change to the character sheet", self.turn)
        self.assertIn("current HP is on their character sheet", self.end)


class ContinuityRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skill = _read("SKILL.md")
        cls.branches = _read("SKILL-branches.md")
        cls.state = _read("templates/state.md")
        cls.sheet = _read("templates/character-sheet.md")

    def test_quests_are_written_the_turn_they_change(self):
        self.assertIn("A job given or finished is written down the turn it happens", self.skill)
        turn = _section(self.branches, "## ACTIVE — Narration Turn")
        self.assertIn("`state.md → ## Active Quests` now", turn)
        self.assertIn("## Active Quests", self.state)

    def test_npc_looks_are_read_before_they_are_described(self):
        self.assertIn("or describing how they look", self.skill)

    def test_a_new_character_is_tied_into_the_story(self):
        new = _section(self.branches, "## `/gm character new`")
        self.assertIn("Tie the character into the story", new)
        self.assertIn("Active hooks", self.sheet)
        self.assertIn("## Open Threads & Rumours", self.state)

    def test_level_up_rule_is_stated(self):
        self.assertIn("Levelling up raises maximum HP; it never heals", self.skill)


class LevelUpHitPointTests(unittest.TestCase):
    def test_current_rises_by_the_gain(self):
        self.assertEqual(character.hp_after_level(9, 12, 8), (17, 20))

    def test_zero_stays_zero(self):
        self.assertEqual(character.hp_after_level(0, 25, 10), (0, 35))

    def test_never_above_the_new_maximum(self):
        self.assertEqual(character.hp_after_level(30, 25, 4), (29, 29))

    def test_cli_prints_the_new_current_and_max(self):
        r = subprocess.run(
            [sys.executable, str(DND5E), "levelup", "--class", "fighter", "--from", "4",
             "--hp-roll", "6", "--con-mod", "2", "--hp", "0", "--max-hp", "36"],
            capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HP: 0/36 → 0/44", r.stdout)
        self.assertIn("still down", r.stdout)


if __name__ == "__main__":
    unittest.main()
