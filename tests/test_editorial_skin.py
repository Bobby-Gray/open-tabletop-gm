"""Tests for Display Editorial (Colossal) skin and inline JS syntax."""

import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "display" / "templates" / "index.html"
NODE_FALLBACK = pathlib.Path("/Users/Ninzero/.nvm/versions/node/v24.16.0/bin/node")


def _find_node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    if NODE_FALLBACK.is_file():
        return str(NODE_FALLBACK)
    return None


class EditorialSkinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = INDEX_HTML.read_text(encoding="utf-8")

    def test_skins_registry_and_editorial_css_present(self):
        self.assertIn("window._SKINS", self.src)
        self.assertIn("id: 'vellum'", self.src)
        self.assertIn("id: 'editorial'", self.src)
        self.assertIn(':root[data-skin="editorial"]', self.src)
        self.assertIn(':root[data-skin="editorial"][data-theme="light"]', self.src)
        self.assertIn("id=\"skin-select\"", self.src)
        self.assertIn("id=\"ph-skin-select\"", self.src)
        self.assertIn("Newsreader", self.src)
        self.assertIn("Syne", self.src)

    def test_ruleset_badge_uses_logical_or_and_straight_quotes_preserved(self):
        self.assertIn("payload.stats.system_version || payload.stats.ruleset || ''", self.src)
        self.assertIn("font-family: 'GM Straight Quotes'", self.src)
        self.assertIn("window.GM_UI_MANIFEST", self.src)

    def test_all_inline_scripts_pass_node_syntax_check(self):
        node = _find_node()
        if not node:
            self.skipTest("node binary unavailable for JS syntax check")
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", self.src, re.S)
        self.assertGreaterEqual(len(scripts), 2)
        for idx, body in enumerate(scripts):
            with self.subTest(script_index=idx):
                cleaned = re.sub(r"\{\{.*?\}\}", "null", body)
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".js", encoding="utf-8", delete=True
                ) as tmp:
                    tmp.write(cleaned)
                    tmp.flush()
                    proc = subprocess.run(
                        [node, "--check", tmp.name],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        check=False,
                    )
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"Script block #{idx} failed node --check:\n{proc.stderr}",
                    )


if __name__ == "__main__":
    unittest.main()
