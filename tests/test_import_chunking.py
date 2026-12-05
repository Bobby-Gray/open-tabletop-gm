"""An imported module keeps its line structure, in every script.

WHY
===
import_campaign.py chunked a source with `text.split()` and handed each chunk
back as `" ".join(words)`. Two kinds of damage followed:

  * Every newline was lost. Headings, tables, stat blocks and read-aloud boxes
    arrived as one run-on line, so the GM mapping a module into campaign files
    could not tell a chapter title from the paragraph after it.
  * A script written without spaces has one "word" per paragraph. A Chinese or
    Japanese module came out as a single chunk however long it was, so the
    `--chunk N` paging that exists for large sources did nothing for it.

Chunks are now measured in characters and cut on line ends, verbatim.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "import_campaign.py"
_spec = importlib.util.spec_from_file_location("import_campaign_under_test", SCRIPT)
imp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(imp)

MODULE_MD = """# Chapter 1: The Sunken Road

| Roll | Encounter |
|------|-----------|
| 1-2  | 2 wolves  |
| 3-6  | a merchant |

> Read aloud: the road dips beneath black water.

## Area 1 — The Ford
"""


class StructureTests(unittest.TestCase):

    def test_line_structure_survives_chunking(self):
        chunk = imp.chunk_text(MODULE_MD, 0)
        self.assertEqual(chunk, MODULE_MD)
        self.assertIn("\n| 1-2  | 2 wolves  |\n", chunk)

    def test_chunks_reassemble_to_the_source_exactly(self):
        text = (MODULE_MD * 400)
        chunks = imp.split_chunks(text)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), text)
        for c in chunks:
            self.assertLessEqual(len(c), imp.CHUNK_CHARS)

    def test_cuts_fall_on_line_ends(self):
        text = MODULE_MD * 400
        for c in imp.split_chunks(text)[:-1]:
            self.assertTrue(c.endswith("\n"), "a chunk ended mid-line")


class NoSpaceScriptTests(unittest.TestCase):

    def test_a_cjk_module_is_paged_like_any_other(self):
        para = "洞窟の奥で古い祭壇が青く光った。" * 2500          # ~40,000 chars, no spaces
        text = "# 第一章 沈んだ道\n\n" + para + "\n\n## 第二節\n"
        self.assertGreater(imp.total_chunks(text), 1,
                           "a whole Japanese module came back as one chunk")
        chunks = imp.split_chunks(text)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(chunks[0].startswith("# 第一章 沈んだ道\n\n"))
        for c in chunks:
            self.assertLessEqual(len(c), imp.CHUNK_CHARS)


class CliTests(unittest.TestCase):

    def test_resume_to_the_final_chunk_and_publish_only_complete_source(self):
        with tempfile.TemporaryDirectory() as td:
            # Text that splits between the first scene and the final character.
            root = pathlib.Path(td)
            # Build the same UTF-8 filename a shell supplies, even when this
            # test runner's POSIX filesystem encoding is ASCII.
            filename = "雾港 手稿.md"
            book = root / (os.fsdecode(filename.encode("utf-8")) if os.name == "posix" else filename)
            book.write_text("潮" * 6000 + "\n尾声：叶舟归还灯塔。", encoding="utf-8")
            camp = root / "campaigns" / "port"
            src = camp / "source"
            src.mkdir(parents=True)
            (camp / "state.md").write_text("# port", encoding="utf-8")
            env = dict(os.environ, AGY_GM_DATA_OVERRIDE=td)
            def run(*args, ok=True):
                r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/gm.py"), "scripts/import_campaign.py",
                                    str(book), "-c", "port", *args],
                                   capture_output=True, text=True, encoding="utf-8", env=env)
                self.assertEqual(r.returncode == 0, ok, r.stderr)
                return r.stdout if ok else r.stderr

            self.assertIn("雾港 手稿.md", run("--info"))
            self.assertEqual(json.loads(run("--progress"))["status"], "new")
            first = json.loads(run("--prepare", "--model", "neon"))
            self.assertEqual(first["total_chunks"], 2)
            self.assertIn("Read --chunk 0", run("--complete", "0", "--chapter", "1.1", ok=False))
            first_chunk = run("--chunk", "0")
            (src / "1.1.md").write_text(first_chunk, encoding="utf-8")
            run("--complete", "0", "--chapter", "1.1")
            self.assertIn("Unprocessed", run("--publish", ok=False))
            self.assertFalse((camp / "source-index.md").exists())
            self.assertIn("neon", run("--prepare", "--model", "carbon", ok=False))
            resume = json.loads(run("--prepare"))
            self.assertEqual((resume["model"], resume["next_chunk"]), ("neon", 1))
            self.assertIn("neon", run("--chunk", "1", "--model", "carbon", ok=False))
            self.assertIn("Read --chunk 1", run("--complete", "1", "--chapter", "1.2", ok=False))
            final = run("--chunk", "1", "--model", "gemini-4-neon-medium")
            self.assertIn("叶舟", final)
            (src / "1.2.md").write_text(final, encoding="utf-8")
            self.assertIn("neon", run("--complete", "1", "--chapter", "1.2", "--model", "carbon", ok=False))
            run("--complete", "1", "--chapter", "1.2")
            run("--complete", "1", "--chapter", "1.2")
            (camp / "arc.md").write_text('- id: "1.1"\n- id: "1.2"', encoding="utf-8")
            (camp / "source-index.draft.md").write_text("source/1.1.md\nsource/1.2.md", encoding="utf-8")
            (src / "1.3.md").write_text("End notes", encoding="utf-8")
            self.assertIn("--remap", run("--complete", "1", "--chapter", "1.2", "--chapter", "1.3", ok=False))
            remapped = json.loads(run("--complete", "1", "--remap", "--chapter", "1.2", "--chapter", "1.3"))
            self.assertEqual(remapped["completed"]["1"], ["1.2", "1.3"])
            run("--complete", "1", "--chapter", "1.2", "--chapter", "1.3")
            (camp / "arc.md").write_text('- id: "1.1"\n- id: "1.2"\n- id: "1.3"', encoding="utf-8")
            (camp / "source-index.draft.md").write_text("source/1.1.md\nsource/1.2.md\nsource/1.3.md", encoding="utf-8")
            # A translated, structured chapter can cover the full ending.
            (src / "1.2.md").write_text("## Finale\nYe Zhou restores the lighthouse.", encoding="utf-8")
            self.assertIn("neon", run("--publish", "--model", "carbon", ok=False))
            self.assertEqual(json.loads(run("--publish", "--model", "neon"))["status"], "published")
            self.assertEqual(json.loads(run("--publish"))["model"], "neon")
            self.assertIn("Published", run("--complete", "1", "--remap", "--chapter", "1.2", ok=False))
            self.assertEqual(sorted(p.name for p in src.iterdir()), ["1.1.md", "1.2.md", "1.3.md"])
            self.assertIn("restores the lighthouse", (src / "1.2.md").read_text(encoding="utf-8"))

    def test_chunk_flag_prints_verbatim(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "mod.md"
            p.write_text(MODULE_MD, encoding="utf-8")
            # No PYTHONIOENCODING: under the non-UTF-8 CI job this is the
            # console a Windows code page gives, and the em-dash in the module
            # used to raise UnicodeEncodeError on the way out.
            env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
            r = subprocess.run([sys.executable, str(SCRIPT), str(p), "--chunk", "0"],
                               capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, MODULE_MD)
            r = subprocess.run([sys.executable, str(SCRIPT), str(p), "--chunk", "5"],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
