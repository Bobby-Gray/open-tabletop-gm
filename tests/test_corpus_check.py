"""
test_corpus_check.py — lazy-corpus layout validator. Confirms arc.md /
source-index.md / source/<id>.md consistency checks, and that a non-corpus
campaign is a clean no-op.
"""
import importlib.util
import os
import pathlib
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"


def _import(name, filename):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS / filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CorpusCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cc = _import("corpus_check", "corpus_check.py")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._saved = {
            k: os.environ.get(k)
            for k in ("AGY_GM_CAMPAIGN_ROOT", "GM_CAMPAIGN_ROOT")
        }
        os.environ["AGY_GM_CAMPAIGN_ROOT"] = self.tmp.name
        self.camp = pathlib.Path(self.tmp.name) / "campaigns" / "c"
        self.camp.mkdir(parents=True)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _corpus(self, ids, indexed=None, with_arc=True):
        indexed = ids if indexed is None else indexed
        src = self.camp / "source"
        src.mkdir(exist_ok=True)
        for cid in ids:
            (src / f"{cid}.md").write_text("source text", encoding="utf-8")
        idx = "# Source index\n" + "\n".join(
            f"- {cid}: source/{cid}.md — scope" for cid in indexed
        )
        (self.camp / "source-index.md").write_text(idx, encoding="utf-8")
        if with_arc:
            arc = "# Arc\n" + "\n".join(f'- id: "{cid}"' for cid in indexed)
            (self.camp / "arc.md").write_text(arc, encoding="utf-8")

    def test_non_corpus_campaign_is_clean_noop(self):
        code, msgs = self.cc.check("c")
        self.assertEqual(code, 0)
        self.assertTrue(any("nothing to check" in m for m in msgs))

    def test_well_formed_corpus_passes(self):
        self._corpus(["1.1", "1.2", "2.1"])
        code, msgs = self.cc.check("c")
        self.assertEqual(code, 0, msg=msgs)

    def test_missing_source_file_flagged(self):
        self._corpus(["1.1", "1.2"], indexed=["1.1", "1.2", "1.3"])
        code, msgs = self.cc.check("c")
        self.assertEqual(code, 1)
        self.assertTrue(any("1.3" in m and "no source" in m for m in msgs))

    def test_orphan_source_file_flagged(self):
        self._corpus(["1.1", "1.2"], indexed=["1.1"])
        code, msgs = self.cc.check("c")
        self.assertEqual(code, 1)
        self.assertTrue(any("orphan" in m and "1.2" in m for m in msgs))

    def test_missing_arc_flagged(self):
        self._corpus(["1.1"], with_arc=False)
        code, msgs = self.cc.check("c")
        self.assertEqual(code, 1)
        self.assertTrue(any("arc.md" in m for m in msgs))

    def test_arc_references_missing_chapter_and_oversized_chinese(self):
        self._corpus(["1.1"])
        (self.camp / "arc.md").write_text('- id: "1.1"\n- id: "9.9"', encoding="utf-8")
        (self.camp / "source" / "1.1.md").write_text("雪" * 100000, encoding="utf-8")
        code, issues = self.cc.check("c")
        self.assertEqual(code, 1)
        self.assertTrue(any("arc.md" in msg and "9.9" in msg for msg in issues))
        self.assertTrue(any("oversized" in msg and "1.1" in msg for msg in issues))

    def test_swapped_chapter_references_in_tree_and_index(self):
        self._corpus(["1.1", "1.2"])
        (self.camp / "arc.md").write_text(
            '- id: "1.1"\n  source_ref: "source/1.2.md"\n'
            '- source_ref: "source/1.1.md"\n  id: "1.2"\n', encoding="utf-8")
        (self.camp / "source-index.md").write_text(
            "| 1.1 | source/1.2.md |\n| 1.2 | source/1.1.md |", encoding="utf-8")
        code, issues = self.cc.check("c")
        self.assertEqual(code, 1)
        for document in ("arc.md", "source-index.md"):
            self.assertIn(f"{document} chapter '1.1' points to source/1.2.md", issues)
            self.assertIn(f"{document} chapter '1.2' points to source/1.1.md", issues)

    def test_empty_arc_does_not_approve_an_index(self):
        self._corpus(["1.1"])
        (self.camp / "arc.md").write_text("# Arc", encoding="utf-8")
        code, issues = self.cc.check("c")
        self.assertEqual(code, 1)
        self.assertTrue(any("arc.md" in msg and "1.1" in msg for msg in issues))

    def test_missing_campaign(self):
        code, msgs = self.cc.check("does-not-exist")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
