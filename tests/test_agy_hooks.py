"""Tests for root hooks.json, companion agent/template, and autosave_checkpoint.py."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
HOOK = ROOT / "scripts" / "autosave_checkpoint.py"


class AgyHooksAndAgentTests(unittest.TestCase):
    def test_hooks_json_schema_has_only_session_start_and_stop(self):
        hooks_path = ROOT / "hooks.json"
        self.assertTrue(hooks_path.is_file(), "root hooks.json missing")
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("gm-continuity", data)
        entry = data["gm-continuity"]
        self.assertIn("SessionStart", entry)
        self.assertIn("Stop", entry)
        self.assertNotIn("PreToolUse", entry, "Must never auto-allow PreToolUse tools")

    def test_companion_agent_and_template_multi_system(self):
        agent_path = ROOT / "agents" / "companion.md"
        tmpl_path = ROOT / "templates" / "companion.md"
        self.assertTrue(agent_path.is_file(), "agents/companion.md missing")
        self.assertTrue(tmpl_path.is_file(), "templates/companion.md missing")

        agent = agent_path.read_text(encoding="utf-8")
        self.assertTrue(agent.startswith("---\n"))
        self.assertIn("name: companion", agent)
        self.assertIn("model: inherit", agent)
        self.assertIn("tools: []", agent)
        self.assertNotIn("/dm:dnd", agent)
        self.assertIn("pf2e", agent)
        self.assertIn("cwn", agent)

        tmpl = tmpl_path.read_text(encoding="utf-8")
        self.assertIn("**System Module:**", tmpl)
        self.assertIn("## Journal", tmpl)


class AutosaveCheckpointTests(unittest.TestCase):
    def _setup_env(self, tmp: str, *, active: bool = True, autosave_flag: str = "autosave: on"):
        root = pathlib.Path(tmp)
        camp_root = root / "campaigns_root"
        rt_dir = root / "runtime"
        rt_dir.mkdir(parents=True, exist_ok=True)
        camp_dir = camp_root / "campaigns" / "iron-haven"
        camp_dir.mkdir(parents=True, exist_ok=True)
        (camp_dir / "state.md").write_text(
            f"# Campaign: iron-haven\n**System Module:** dnd5e\n\n## Session Flags\n- {autosave_flag}\n",
            encoding="utf-8",
        )
        if active:
            (rt_dir / "active-campaign.json").write_text(
                json.dumps({"name": "iron-haven"}),
                encoding="utf-8",
            )
        env = os.environ.copy()
        env["AGY_GM_CAMPAIGN_ROOT"] = str(camp_root)
        env["AGY_GM_RUNTIME_DIR"] = str(rt_dir)
        return env, rt_dir, camp_dir

    def _run_hook(self, args: list[str], stdin_payload: dict | None, env: dict[str, str]):
        return subprocess.run(
            [sys.executable, str(HOOK), *args],
            input=json.dumps(stdin_payload) if stdin_payload is not None else "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

    def test_session_start_shares_binding_id_for_first_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, _, _ = self._setup_env(tmp, active=False)
            res = self._run_hook(["--session-start"], {"conversationId": "conv-1", "hookEventName": "SessionStart"}, env)
            self.assertEqual(res.returncode, 0, res.stderr)
            message = json.loads(res.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("conv-1", message)
            self.assertNotIn("iron-haven", message)

    def test_session_start_active_campaign_injects_system_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, _, _ = self._setup_env(tmp, active=True)
            res = self._run_hook(["--session-start"], {"conversationId": "conv-1", "hookEventName": "SessionStart"}, env)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            steps = out.get("injectSteps", [])
            self.assertEqual(len(steps), 1)
            msg = steps[0]["systemMessage"]["systemMessage"]
            self.assertIn("iron-haven", msg)
            self.assertIn("/gm load", msg)

    def test_stop_cadence_snapshots_every_turn_and_continues_on_nth(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, rt_dir, _ = self._setup_env(tmp, active=True)
            env["AGY_GM_AUTOSAVE_EVERY"] = "3"
            payload = {"conversationId": "c1", "continuationActive": False, "terminationReason": "NO_TOOL_CALL"}

            bind = self._run_hook(["--bind", "iron-haven", "--session-id", "c1"], {}, env)
            self.assertEqual(bind.returncode, 0, bind.stderr)
            self.assertEqual(json.loads(self._run_hook([], {"conversationId": "ordinary"}, env).stdout), {"decision": "stop"})
            self.assertFalse(any((rt_dir).glob("iron-haven-*.autocheckpoint.md")))
            for turn in (1, 2):
                res = self._run_hook([], payload, env)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(json.loads(res.stdout), {"decision": "stop"})
                self.assertTrue(any((rt_dir).glob("iron-haven-*.autocheckpoint.md")))

            # 3rd turn hits cadence -> decision: continue
            res3 = self._run_hook([], payload, env)
            self.assertEqual(res3.returncode, 0, res3.stderr)
            out3 = json.loads(res3.stdout)
            self.assertEqual(out3.get("decision"), "continue")
            self.assertIn("Live State Flags", out3.get("reason", ""))

            # Inside continuationActive=True -> never loops
            loop_guard = self._run_hook([], {"conversationId": "c1", "continuationActive": True, "terminationReason": "NO_TOOL_CALL"}, env)
            self.assertEqual(json.loads(loop_guard.stdout), {"decision": "stop"})

            # Non-NO_TOOL_CALL termination -> stop cleanly
            err_guard = self._run_hook([], {"conversationId": "c1", "continuationActive": False, "terminationReason": "ERROR"}, env)
            self.assertEqual(json.loads(err_guard.stdout), {"decision": "stop"})

    def test_autosave_off_is_respected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, rt_dir, _ = self._setup_env(tmp, active=True, autosave_flag="autosave: off")
            env["AGY_GM_AUTOSAVE_EVERY"] = "1"
            bind = self._run_hook(["--bind", "iron-haven", "--session-id", "c2"], {}, env)
            self.assertEqual(bind.returncode, 0, bind.stderr)
            res = self._run_hook([], {"conversationId": "c2", "terminationReason": "NO_TOOL_CALL"}, env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(json.loads(res.stdout), {"decision": "stop"})
            self.assertFalse(any((rt_dir).glob("iron-haven-*.autocheckpoint.md")))

    def test_template_flags_and_concurrent_game_bindings(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, rt, first = self._setup_env(tmp)
            second = first.parent / "harbor"
            second.mkdir()
            template = (ROOT / "templates" / "state.md").read_text(encoding="utf-8")
            for slug, directory in (("iron-haven", first), ("harbor", second)):
                (directory / "state.md").write_text(template, encoding="utf-8")
                bound = self._run_hook(["--bind", slug, "--session-id", slug], {}, env)
                self.assertEqual(bound.returncode, 0, bound.stderr)
            def stop(sid):
                return json.loads(self._run_hook(["--every", "1"], {"conversationId": sid}, env).stdout)["decision"]
            for value, decision in (("off", "stop"), ("on", "continue"), ("", "continue")):
                flags = "- autosave: " + value if value else "# autosave: off"
                (first / "state.md").write_text(template.replace("## GM Style Notes", flags + "\n## GM Style Notes"), encoding="utf-8")
                self.assertEqual(stop("iron-haven"), decision)
                if value == "off":
                    self.assertFalse(any((rt).glob("iron-haven-*.autocheckpoint.md")))
            self.assertEqual(stop("ordinary"), "stop")
            self.assertEqual(stop("harbor"), "continue")
            self.assertTrue(any((rt).glob("harbor-*.autocheckpoint.md")))
            for sid in ("harbor", "iron-haven"):
                self.assertEqual(self._run_hook(["--unbind", "--session-id", sid], {}, env).returncode, 0)
                self.assertEqual(stop(sid), "stop")


if __name__ == "__main__":
    unittest.main()


def test_qualified_global_save_stays_bound_across_stop(tmp_path, monkeypatch):
    workspace = tmp_path / "work"
    workspace.mkdir()
    primary = tmp_path / "primary"
    legacy = tmp_path / "legacy"
    for folder in (primary, legacy):
        camp = folder / "campaigns/Harbor"
        camp.mkdir(parents=True)
        (camp / "state.md").write_text(folder.name, encoding="utf-8")
    monkeypatch.setenv("AGY_GM_CAMPAIGN_ROOT", str(primary))
    monkeypatch.delenv("AGY_GM_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("GM_RUNTIME_DIR", raising=False)
    for shared in (True, False):
        if shared:
            monkeypatch.setenv("PLUGIN_DATA", str(tmp_path / "shared"))
        else:
            monkeypatch.delenv("PLUGIN_DATA", raising=False)
        for i, root in enumerate((primary, legacy)):
            session = f"{shared}-{i}"
            subprocess.run([sys.executable, "-B", str(ROOT / "scripts/gm.py"), "--data-root", str(root),
                            "scripts/autosave_checkpoint.py", "--bind", "Harbor", "--session-id", session],
                           cwd=workspace, check=True)
            subprocess.run([sys.executable, "-B", str(HOOK)], cwd=workspace, check=True, capture_output=True,
                           input=json.dumps({"conversationId": session, "workspacePaths": [str(workspace)]}).encode())
        if shared:
            bodies = sorted(p.read_text(encoding="utf-8") for p in (tmp_path / "shared").glob("Harbor-*.autocheckpoint.md"))
            assert bodies == ["legacy", "primary"]
        else:
            for root in (primary, legacy):
                files = list((root / ".runtime").glob("Harbor-*.autocheckpoint.md"))
                assert [p.read_text(encoding="utf-8") for p in files] == [root.name]
