"""Tests for gm_graph.py --mermaid flowchart output."""

import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "scripts" / "gm.py"


class GraphMermaidTests(unittest.TestCase):
    def _run(self, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", str(LAUNCHER), "scripts/gm_graph.py",
             *(os.fsdecode(a.encode("utf-8")) for a in args)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

    def _seed_campaign(self, tmp: str) -> tuple[dict[str, str], str]:
        root = pathlib.Path(tmp)
        camp_root = root / "campaigns_root"
        rt_dir = root / "runtime"
        rt_dir.mkdir(parents=True, exist_ok=True)
        camp_dir = camp_root / "campaigns" / "lantern-port"
        camp_dir.mkdir(parents=True, exist_ok=True)
        (camp_dir / "state.md").write_text(
            "# Campaign: lantern-port\n**System Module:** dnd5e\n**Session count:** 2\n",
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["AGY_GM_CAMPAIGN_ROOT"] = str(camp_root)
        env["AGY_GM_RUNTIME_DIR"] = str(rt_dir)

        self.assertEqual(self._run(["init", "--campaign", "lantern-port"], env).returncode, 0)
        self.assertEqual(
            self._run(["add-node", "--campaign", "lantern-port", "--id", "place_harbor_north", "--type", "place", "--name", "Harbor (North)"], env).returncode,
            0,
        )
        self.assertEqual(
            self._run(["add-node", "--campaign", "lantern-port", "--id", "npc_voss_the_fox", "--type", "npc", "--name", 'Voss "The Fox"'], env).returncode,
            0,
        )
        self.assertEqual(
            self._run(["add-node", "--campaign", "lantern-port", "--type", "npc", "--name", "林老板"], env).returncode,
            0,
        )
        self.assertEqual(
            self._run(
                [
                    "add-edge",
                    "--campaign", "lantern-port",
                    "--from", "npc_voss_the_fox",
                    "--to", "place_harbor_north",
                    "--type", "controls",
                    "--since", "1",
                ],
                env,
            ).returncode,
            0,
        )
        self.assertEqual(
            self._run(
                [
                    "add-edge",
                    "--campaign", "lantern-port",
                    "--from", "npc_林老板",
                    "--to", "npc_voss_the_fox",
                    "--type", "owes",
                    "--since", "2",
                ],
                env,
            ).returncode,
            0,
        )
        return env, "lantern-port"

    def test_scene_context_subgraph_and_list_mermaid(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, camp = self._seed_campaign(tmp)

            sc = self._run(
                ["scene-context", "--campaign", camp, "--place", "place_harbor_north", "--mermaid"],
                env,
            )
            self.assertEqual(sc.returncode, 0, sc.stderr)
            self.assertTrue(sc.stdout.startswith("flowchart LR\n"))
            self.assertIn('["Harbor (North) (place)"]', sc.stdout)
            self.assertIn('["Voss &quot;The Fox&quot; (npc)"]', sc.stdout)
            self.assertIn('["林老板 (npc)"]', sc.stdout)
            self.assertIn('-->|"controls (s1+)"|', sc.stdout)
            self.assertIn('-->|"owes (s2+)"|', sc.stdout)

            sg = self._run(
                ["subgraph", "--campaign", camp, "--seed", "place_harbor_north", "--hops", "1", "--mermaid"],
                env,
            )
            self.assertEqual(sg.returncode, 0, sg.stderr)
            self.assertTrue(sg.stdout.startswith("flowchart LR\n"))
            self.assertIn('-->|"controls (s1+)"|', sg.stdout)

            lst = self._run(["list", "--campaign", camp, "--type", "npc", "--mermaid"], env)
            self.assertEqual(lst.returncode, 0, lst.stderr)
            self.assertTrue(lst.stdout.startswith("flowchart LR\n"))
            self.assertIn('["林老板 (npc)"]', lst.stdout)
            self.assertNotIn("place_harbor_north", lst.stdout)


if __name__ == "__main__":
    unittest.main()
