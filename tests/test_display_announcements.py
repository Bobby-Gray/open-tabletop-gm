"""calendar.py posts the new date to the display; tracker.py posts nothing.

Both scripts sent one-line announcements with
`subprocess.Popen(..., capture_output=True, timeout=3)`. Popen accepts neither
keyword, so every call raised TypeError before send.py started, and a bare
`except Exception` swallowed it: nothing ever reached the display.

calendar.py's date line now goes out. tracker.py's announcements are removed
instead: the GM tracks enemies with tracker.py too, so they would post an
enemy's conditions and concentration to the players' feed, and its effect
lines would repeat what the GM already posts with `send.py --effect-start` /
`--effect-end`. Its condition push to the sidebar (push_stats.py) stays.

Each test runs a copy of scripts/ whose display/ holds stand-ins
(tests/_isolated_skill.py), so no test here can post to a running display.
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _isolated_skill import calls, isolated_skill, write_stubs  # noqa: E402

CAMP = "announce"
MONTHS = "Frostfall,Deepwinter,Thawmonth,Seedtime,Bloomtide,Highsun,Harvestmoon,Duskfall"


class AnnouncementTests(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        self.scripts = isolated_skill(base)
        self.env = dict(os.environ, GM_CAMPAIGN_ROOT=str(base / "data"))

    def run_script(self, script, *args):
        r = subprocess.run([sys.executable, str(self.scripts / script), "-c", CAMP, *args],
                           capture_output=True, encoding="utf-8", env=self.env,
                           stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def sent(self):
        return calls(self.scripts, "send.py")

    def init_calendar(self):
        self.run_script("calendar.py", "init", "--date", "15 Harvestmoon 1247",
                        "--time", "morning", "--months", MONTHS)

    def test_calendar_advance_announces_the_new_date(self):
        self.init_calendar()
        self.run_script("calendar.py", "advance", "2", "days")
        sent = self.sent()
        self.assertEqual(len(sent), 1, sent)
        argv, body = sent[0]
        self.assertEqual(argv, ["--dice"])
        self.assertTrue(body.startswith("📅 "), body)
        self.assertIn("17 Harvestmoon 1247", body)

    def test_each_date_command_announces(self):
        self.init_calendar()
        self.run_script("calendar.py", "rest", "short")
        self.run_script("calendar.py", "time", "evening")
        self.run_script("calendar.py", "set", "1 Duskfall 1247")
        self.assertEqual(len(self.sent()), 3, self.sent())

    def test_tracker_posts_nothing_to_the_feed(self):
        out = "".join(self.run_script("tracker.py", *cmd) for cmd in (
            ("effect", "start", "Grukk", "Invisibility", "1h", "conc"),
            ("effect", "end", "Grukk", "Invisibility"),
            ("effect", "start", "Grukk", "Ward", "8h"),
            ("effect", "advance", "8h"),
            ("condition", "add", "Grukk", "poisoned"),
            ("condition", "remove", "Grukk", "poisoned"),
            ("condition", "add", "Grukk", "prone"),
            ("condition", "clear", "Grukk"),
            ("concentrate", "Grukk", "Bless"),
            ("concentrate", "Grukk", "break"),
            ("saves", "Grukk", "success"),
            ("saves", "Grukk", "stable"),
        ))
        self.assertEqual(self.sent(), [])
        # The terminal still gets the expiry warning (the headless fallback),
        # and the sidebar still gets the condition list.
        self.assertIn("Ward EXPIRED", out)
        self.assertIn(["--player", "Grukk", "--conditions", "poisoned"],
                      [argv for argv, _ in calls(self.scripts, "push_stats.py")])

    def test_a_failed_send_does_not_fail_the_command(self):
        self.init_calendar()
        write_stubs(self.scripts.parent / "display", exit_code=3)
        self.run_script("calendar.py", "advance", "1", "day")
        self.assertEqual(len(self.sent()), 1)

    def test_a_display_that_hangs_costs_three_seconds_at_most(self):
        self.init_calendar()
        write_stubs(self.scripts.parent / "display", sleep=30)
        start = time.monotonic()
        self.run_script("calendar.py", "advance", "1", "day")
        self.assertLess(time.monotonic() - start, 15)


if __name__ == "__main__":
    unittest.main()
