"""Tests for Gemini 4 Hydrogen routing in dm_help.py and gm_graph.py --llm."""

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
GRAPH = ROOT / "scripts" / "gm_graph.py"


def _load_dm_help():
    spec = importlib.util.spec_from_file_location("dm_help_under_test", ROOT / "display" / "dm_help.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DmHelpBackendTests(unittest.TestCase):
    def setUp(self):
        self.dm_help = _load_dm_help()
        self._saved = os.environ.copy()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)

    def _clear_hint_env(self):
        for k in (
            "AGY_GM_HINT_CMD",
            "OTGM_HINT_CMD",
            "AGY_GM_LIGHT_MODEL",
            "OTGM_HINT_MODEL",
        ):
            os.environ.pop(k, None)

    def test_explicit_env_override_takes_priority(self):
        self._clear_hint_env()
        os.environ["AGY_GM_HINT_CMD"] = "custom-cli --fast"
        argv, stdin_txt = self.dm_help._resolve_hint_backend("SYS", "PROMPT")
        self.assertEqual(argv.argv, ["custom-cli", "--fast"])
        self.assertIn("SYS", stdin_txt)
        self.assertIn("PROMPT", stdin_txt)

    def test_prefers_agy_hydrogen_default(self):
        self._clear_hint_env()
        with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name == "agy" else None):
            argv, stdin_txt = self.dm_help._resolve_hint_backend("SYS", "PROMPT")
        self.assertEqual(argv.argv, ["agy", "--disable-slash-commands", "--model", "gemini-4-hydrogen-low",
                                    "--input-format", "stream-json", "--output-format", "stream-json"])
        self.assertIn("PROMPT", stdin_txt)

    def test_light_model_env_overrides_default_hydrogen(self):
        self._clear_hint_env()
        os.environ["AGY_GM_LIGHT_MODEL"] = "neon"
        with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name == "agy" else None):
            argv, _ = self.dm_help._resolve_hint_backend("SYS", "PROMPT")
        self.assertIn("gemini-4-neon-medium", argv.argv)

    def test_other_clients_on_path_receive_no_implicit_prompts(self):
        self._clear_hint_env()
        with mock.patch("shutil.which", side_effect=lambda name: f"/bin/{name}" if name != "agy" else None):
            self.assertEqual(self.dm_help._resolve_hint_backend("SYS", "PROMPT"), (None, None))


class GraphLlmExtractTests(unittest.TestCase):
    def test_resolve_extract_llm_cmd_routing_and_fallbacks(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("gm_graph_under_test", GRAPH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        saved = os.environ.copy()
        try:
            for k in ("AGY_GM_EXTRACT_CMD", "OTGM_EXTRACT_CMD", "AGY_GM_LIGHT_MODEL"):
                os.environ.pop(k, None)

            with mock.patch("shutil.which", side_effect=lambda n: "/usr/bin/agy" if n == "agy" else None):
                argv = mod._resolve_extract_llm_cmd("")
            self.assertEqual(argv.argv, ["agy", "--disable-slash-commands", "--model", "gemini-4-hydrogen-low",
                                    "--input-format", "stream-json", "--output-format", "stream-json"])

            os.environ["AGY_GM_LIGHT_MODEL"] = "neon"
            with mock.patch("shutil.which", side_effect=lambda n: "/usr/bin/agy" if n == "agy" else None):
                argv = mod._resolve_extract_llm_cmd("")
            self.assertIn("gemini-4-neon-medium", argv.argv)
            os.environ.pop("AGY_GM_LIGHT_MODEL", None)

            with mock.patch("shutil.which", side_effect=lambda n: f"/bin/{n}" if n != "agy" else None):
                self.assertIsNone(mod._resolve_extract_llm_cmd(""))
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_llm_extract_with_custom_command_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            camp_root = root / "campaigns_root"
            rt_dir = root / "runtime"
            camp_dir = camp_root / "campaigns" / "test-camp"
            camp_dir.mkdir(parents=True, exist_ok=True)
            rt_dir.mkdir(parents=True, exist_ok=True)
            (camp_dir / "state.md").write_text("# Campaign: test-camp\n", encoding="utf-8")
            (camp_dir / "session-log.md").write_text(
                "## Session 1 — Harbor\nCaptain Voss hired Lyra at the Wharf. 林老板在场。\n",
                encoding="utf-8",
            )

            fake_cli = root / "fake_llm.py"
            fake_cli.write_text(
                'import sys\n'
                'assert "\\u6797\\u8001\\u677f" in sys.stdin.read()\n'
                'print("```json\\n[{\\"from\\": \\"Captain Voss\\", \\"to\\": \\"Lyra\\", '
                '\\"type\\": \\"hired\\", \\"since_session\\": 1, '
                '\\"source\\": {\\"file\\": \\"session-log.md\\", \\"session\\": 1, '
                '\\"anchor\\": \\"Captain Voss hired Lyra\\"}}]\\n```")\n',
                encoding="utf-8",
            )

            env = os.environ.copy()
            env["AGY_GM_CAMPAIGN_ROOT"] = str(camp_root)
            env["AGY_GM_RUNTIME_DIR"] = str(rt_dir)
            env["AGY_GM_EXTRACT_CMD"] = f'"{sys.executable}" "{fake_cli}"'
            env.update(PYTHONIOENCODING="ascii", PYTHONUTF8="0")

            init_proc = subprocess.run(
                [sys.executable, str(GRAPH), "init", "--campaign", "test-camp"],
                capture_output=True, text=True, encoding="utf-8", env=env, check=False,
            )
            self.assertEqual(init_proc.returncode, 0, init_proc.stderr)

            ext_proc = subprocess.run(
                [sys.executable, str(GRAPH), "extract", "--campaign", "test-camp", "--llm", "--apply"],
                capture_output=True, text=True, encoding="utf-8", env=env, check=False,
            )
            self.assertEqual(ext_proc.returncode, 0, ext_proc.stderr)
            self.assertIn("+1 edges", ext_proc.stdout)

            graph_data = json.loads((camp_dir / "graph.json").read_text(encoding="utf-8"))
            self.assertEqual(len(graph_data["edges"]), 1)
            self.assertEqual(graph_data["edges"][0]["type"], "hired")


if __name__ == "__main__":
    unittest.main()
