"""Tests for on-screen dice drawer, /roll-pref, status strip & --xp-award."""

import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
DISPLAY = ROOT / "display"
INDEX_HTML = DISPLAY / "templates" / "index.html"

try:
    import flask  # noqa: F401
    _HAS_FLASK = True
except ImportError:
    _HAS_FLASK = False


def _load_module(path: pathlib.Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class OnscreenDiceDrawerTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = INDEX_HTML.read_text(encoding="utf-8")

    def test_dice_drawer_and_phone_controls_present(self):
        for needle in (
            'id="ed-rail"',
            'id="ed-scrim"',
            'id="ed-launch-dice"',
            'id="dice-drawer"',
            'id="onscreen-dice-row"',
            'id="osd-track"',
            'id="phone-status"',
            'id="ph-roll-opt"',
            'id="ph-roll-val"',
            'window._edOpenDrawer',
            'req.onscreen_targets',
            '_onscreenDiceOn()',
            "fetch('/roll-pref'",
            '_toggleReady(_selectedChar)',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.src)


class SendXpAwardTests(unittest.TestCase):
    def test_send_xp_award_posts_chunk_with_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            env_patch = {
                "AGY_GM_CAMPAIGN_ROOT": str(root / "camp"),
                "AGY_GM_RUNTIME_DIR": str(root / "rt"),
            }
            (root / "rt").mkdir(parents=True, exist_ok=True)
            with mock.patch.dict(os.environ, env_patch):
                send_mod = _load_module(DISPLAY / "send.py", "send_xp_test")
                posted: list[tuple[str, dict]] = []

                def fake_post(url, data, token):
                    posted.append((url, json.loads(data.decode("utf-8"))))
                    return True

                with (
                    mock.patch.object(send_mod, "_post", side_effect=fake_post),
                    mock.patch.object(send_mod, "_read_token", return_value=""),
                    mock.patch.object(sys, "stdin", io.StringIO("")),
                    mock.patch.object(
                        sys,
                        "argv",
                        [
                            "send.py",
                            "--xp-award",
                            json.dumps({"names": ["Aldric", "Lyra"], "xp": 300, "reason": "Watchtower"}),
                        ],
                    ),
                ):
                    send_mod.main()

                self.assertEqual(len(posted), 1)
                url, body = posted[0]
                self.assertTrue(url.endswith("/chunk"))
                self.assertEqual(body["xp_award"]["xp"], 300)
                self.assertIn("Aldric, Lyra", body["text"])
                self.assertIn("300 XP", body["text"])

    def test_send_xp_award_invalid_json_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            env_patch = {
                "AGY_GM_CAMPAIGN_ROOT": str(root / "camp"),
                "AGY_GM_RUNTIME_DIR": str(root / "rt"),
            }
            (root / "rt").mkdir(parents=True, exist_ok=True)
            with mock.patch.dict(os.environ, env_patch):
                send_mod = _load_module(DISPLAY / "send.py", "send_xp_bad_test")
                with (
                    mock.patch.object(sys, "stdin", io.StringIO("")),
                    mock.patch.object(sys, "argv", ["send.py", "--xp-award", "{bad-json"]),
                    mock.patch("sys.stderr", io.StringIO()),
                ):
                    with self.assertRaises(SystemExit) as ctx:
                        send_mod.main()
                self.assertEqual(ctx.exception.code, 1)


@unittest.skipUnless(_HAS_FLASK, "flask required for display endpoint tests")
class DisplayAppPhase4EndpointTests(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._d.name)
        (self.tmp / "camp").mkdir(parents=True, exist_ok=True)
        (self.tmp / "rt").mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "AGY_GM_CAMPAIGN_ROOT": str(self.tmp / "camp"),
                "AGY_GM_RUNTIME_DIR": str(self.tmp / "rt"),
            },
        )
        self._env_patch.start()
        if str(DISPLAY) not in sys.path:
            sys.path.insert(0, str(DISPLAY))
        self.app_mod = _load_module(DISPLAY / "gm-display-app.py", "gm_display_app_phase4_test")
        self.app_mod._lan_token = None
        self.client = self.app_mod.app.test_client()

    def tearDown(self):
        self._env_patch.stop()
        self._d.cleanup()

    def test_chunk_accepts_xp_award_and_persists_tail(self):
        resp = self.client.post(
            "/chunk",
            json={"xp_award": {"names": ["Aldric"], "xp": 250, "summary": "Aldric — 250 XP"}},
        )
        self.assertEqual(resp.status_code, 204)
        self.assertTrue(
            any(item.get("xp_award", {}).get("xp") == 250 for item in self.app_mod._text_log),
            "xp_award should be recorded in _text_log",
        )
        self.assertTrue(
            any(item.get("xp_award", {}).get("xp") == 250 for item in self.app_mod._tail_buffer),
            "xp_award should be recorded in _tail_buffer",
        )

    def test_roll_pref_validates_known_character_and_persists(self):
        with self.app_mod._stats_lock:
            self.app_mod._current_stats["players"] = [{"name": "Aldric"}]
        ok_resp = self.client.post("/roll-pref", json={"character": "Aldric", "mode": "auto"})
        self.assertEqual(ok_resp.status_code, 200)
        prefs = json.loads(pathlib.Path(self.app_mod.ROLL_PREFS_FILE).read_text(encoding="utf-8"))
        self.assertEqual(prefs.get("Aldric"), "auto")

        bad_resp = self.client.post("/roll-pref", json={"character": "Nobody", "mode": "auto"})
        self.assertEqual(bad_resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
