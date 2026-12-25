import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

S = Path(__file__).resolve().parents[1] / "skills/tern-orchestrator/scripts"
sys.path.insert(0, str(S))
import session


class Controls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_isolation_and_reuse(self):
        with patch.object(session, "open_view", return_value=True):
            first = session.session("on", "11", self.root)
            self.assertEqual(first, session.session("on", "11", self.root))
            other = session.session("on", "22", self.root)
        self.assertNotEqual(first["db"], other["db"])
        marker = Path(first["db"]).parent / "dashboard.live"
        marker.touch()
        view = subprocess.Popen([sys.executable, S / "dashboard.py", "--db", first["db"],
                                 "--watch", "5", "--managed"], stdout=subprocess.PIPE, text=True)
        try:
            self.assertIn("ACTIVE", view.stdout.readline())
            self.assertTrue(session.session("status", "11", self.root)["dashboard"])
            self.assertEqual(first, session.session("on", "11", self.root))
            session.session("off", "11", self.root)
            self.assertEqual(view.wait(timeout=3), 0)
            self.assertFalse(session.session("off", "11", self.root)["active"])
            for run, paused in [(first, True), (other, False)]:
                data = subprocess.check_output([sys.executable, S / "board.py", "--db", run["db"], "status"])
                self.assertEqual(json.loads(data)["paused"], paused)
        finally:
            if view.poll() is None:
                view.kill()
                view.wait()
            view.stdout.close()

    def test_no_tern(self):
        with patch.dict("os.environ", {"CODEX_THREAD_ID": "isolated"}):
            run = session.session("on", None, self.root)
            self.assertTrue(run["active"])
            self.assertFalse(run["dashboard"])
            self.assertFalse(session.session("off", None, self.root)["active"])
