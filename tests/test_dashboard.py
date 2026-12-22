import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dashboard


class DashboardTests(unittest.TestCase):
    @patch.dict(os.environ, TERN_PANE="12")
    @patch("dashboard.read")
    def test_discovery(self, read):
        self.assertEqual(dashboard.probe("12", "/"), "self")
        self.assertEqual(dashboard.probe("@focused", "/"), "invalid pane")
        read.assert_not_called()
        meta = {"pane": 13, "foreground": {"name": "tern", "cwd": "/",
                "argv": ["tern", "acp", "--typed=claude"]}}
        read.side_effect = [json.dumps(meta), "Ready\n", json.dumps(meta),
                            "Ready\nApprove?", '{"pane":13,"foreground":{"name":"sh"}}']
        self.assertIn("candidate", dashboard.probe("13", "/"))
        self.assertNotIn("candidate", dashboard.probe("13", "/"))
        self.assertNotIn("candidate", dashboard.probe("13", "/"))
        self.assertTrue(all(c.args[1] in {"capture", "process"} for c in read.call_args_list))

    @patch.dict(os.environ, TERN_PANE="12")
    @patch("dashboard.read")
    def test_ready_with_metadata(self, read):
        meta = json.dumps({"pane": 13, "foreground": {"name": "tern", "cwd": "/",
                           "argv": ["tern", "acp", "--typed=codex"]}})
        timing = "45s · 355K tok · $1.08 this turn · 39.3 tok/s · 03:52 PM"
        read.side_effect = [meta, "Ready\n·\n" + timing, meta, "Ready\nApprove?\n" + timing]
        self.assertIn("candidate", dashboard.probe("13", "/"))
        self.assertNotIn("candidate", dashboard.probe("13", "/"))

    def test_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "db")
            token = "a" * 32
            path = Path(db + ".attempts") / (token + ".json")
            path.parent.mkdir()
            self.assertIsNone(dashboard.diagnostic(db, token))
            path.write_text(json.dumps(dict(token="wrong", pid=12)))
            self.assertIsNone(dashboard.diagnostic(db, token))
            path.write_text(json.dumps(dict(token=token, pid=12, started="Tue Dec 22")))
            self.assertEqual(dashboard.diagnostic(db, token), "PID 12  START Tue Dec 22")

    @patch("dashboard.probe")
    def test_display(self, probe):
        data = {"workspace": "/", "paused": True,
                "agents": [dict(name="1", kind="tern", role="worker", state="busy")],
                "tasks": [dict(id="X", role="worker", state="running", stale=True, age=333,
                               agent="1", deps=["A"], scope=["src"], token="private",
                               evidence="check\x1b[2J")]}
        result = dashboard.render(data, True)
        probe.assert_not_called()
        for key in ("PAUSED", "STALE", "333s", "src", "check"):
            self.assertIn(key, result)
        self.assertNotIn("private", result)
        self.assertNotIn("\x1b", result)
