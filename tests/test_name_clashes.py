"""Name registry clash list + CJK/Hangul honorific prose scanning."""
from __future__ import annotations

import importlib.util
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

_spec = importlib.util.spec_from_file_location("name_registry_clash", SCRIPTS / "name_registry.py")
nr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nr)


class CjkFirstNameTests(unittest.TestCase):
    def test_unspaced_cjk_name_returns_empty(self):
        self.assertEqual(nr.first_name("田中太郎"), "")

    def test_header_row_skips_cjk_table_labels(self):
        with tempfile.TemporaryDirectory() as td:
            camp = pathlib.Path(td)
            (camp / "npcs.md").write_text("| 名字 | 备注 |\n|---|---|\n| 林默 | 掌柜 |\n", encoding="utf-8")
            self.assertEqual(nr._scan_campaign_npcs(camp), ["林默"])


class AllClashesTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"AGY_GM_CAMPAIGN_ROOT": self.td.name})
        self.env.start()
        nr.add("Willa Finch", "pc", "camp", 1)
        nr.add("Aldric Voss", "npc", "camp", 1)

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_explicit_addresses_distinguish_same_surname_alias_and_full_name(self):
        nr.add("林夏", "pc", "camp", 1, ["小林"])
        nr.add("林川", "npc", "camp", 1)
        self.assertFalse(nr.check("林青", "camp")["first_name_clash"])
        self.assertTrue(nr.check("林夏", "camp")["is_duplicate"])
        self.assertEqual([e["name"] for e in nr.check("林夏先生", "camp")["first_name_clash"]], ["林夏"])
        nr.add("张予", "npc", "camp", 1, ["小林先生"])
        self.assertIn(("张予", ["林夏"]), nr.all_first_name_clashes("camp"))
        nr.rebuild()
        self.assertEqual(nr.lookup("林夏")["aliases"], ["小林"])

    def test_same_full_name_has_each_tables_role_and_aliases(self):
        nr.add("林川", "npc", "old", 1, ["江心"])
        nr.add("林川", "pc", "new", 2, ["岸灯"])
        nr.add("小鱼", "npc", "new", 2, ["岸灯"])
        for _ in range(2):
            self.assertEqual(nr.lookup("林川", "old")["type"], "npc")
            self.assertEqual(nr.lookup("林川", "new")["type"], "pc")
            self.assertEqual(nr.lookup("林川", "old")["aliases"], ["江心"])
            self.assertFalse(nr.check("江心", "new")["first_name_clash"])
            self.assertEqual([p["name"] for p in nr.check("岸灯", "new")["first_name_clash"]], ["林川"])
            self.assertEqual(nr.all_first_name_clashes("new"), [("小鱼", ["林川"])])
            nr.rebuild()
        self.assertTrue(nr.check("林川", "new")["is_duplicate"])

    def test_legacy_registry_keeps_alias_scope_when_another_table_registers_a_pc(self):
        data = nr._load()
        old = {"name": "Mira Vale", "slug": "mira_vale", "type": "npc", "aliases": ["North"],
               "first_campaign": "old", "first_session": 1, "currently_active_in": ["old"]}
        data["entries"][old["slug"]] = old
        nr._save(data)
        nr.add("Mira Vale", "pc", "new", 1, ["South"])
        self.assertEqual(nr.lookup("Mira Vale", "old")["aliases"], ["North"])
        self.assertEqual(nr.lookup("Mira Vale", "new")["aliases"], ["South"])

    def test_clashes_lists_existing_npcs(self):
        nr.add("Sister Willa Marsh", "npc", "camp", 2)
        self.assertEqual(nr.all_first_name_clashes("camp"),
                         [("Sister Willa Marsh", ["Willa Finch"])])

    def test_cli_clashes_exits_one_when_clash_present(self):
        env = dict(os.environ)
        run = lambda *a: subprocess.run(
            [sys.executable, str(SCRIPTS / "name_registry.py"), *a],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(run("clashes").returncode, 0)
        nr.add("Lady Willa Torne", "npc", "camp", 2)
        r = run("clashes")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Lady Willa Torne", r.stdout)


class CjkProseScanTests(unittest.TestCase):
    def test_cjk_and_hangul_names_found_by_honorific(self):
        got = nr._prose_name_candidates("田中さんが来た。「李明先生，請坐。」 김민수씨가 왔다.")
        self.assertIn("田中", got)
        self.assertIn("李明", got)
        self.assertIn("김민수", got)

    def test_unspaced_chinese_run_not_cut(self):
        self.assertEqual(nr._prose_name_candidates("你看到李明先生走進來"), [])

    def test_scan_prose_includes_cjk_honorifics(self):
        with tempfile.TemporaryDirectory() as td:
            camp = pathlib.Path(td)
            (camp / "session-log.md").write_text(
                "Élodie Marchand opened the door. 田中さんが笑った。", encoding="utf-8"
            )
            got = nr._scan_prose(camp, set())
            self.assertIn("Élodie Marchand", got)
            self.assertIn("田中", got)


if __name__ == "__main__":
    unittest.main()
