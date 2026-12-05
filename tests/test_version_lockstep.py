"""Ensure root VERSION and plugin.json stay synchronized."""

import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class VersionLockstepTests(unittest.TestCase):
    def test_version_file_matches_plugin_manifest(self):
        version_text = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version_text, r"^\d+\.\d+\.\d+$")

        manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("version"), version_text)

    def test_readme_references_current_major_version(self):
        version_text = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(version_text, readme)
        self.assertRegex(readme, re.escape(version_text))


if __name__ == "__main__":
    unittest.main()
