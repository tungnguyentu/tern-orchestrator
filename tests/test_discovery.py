import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "tern-orchestrator" / "scripts"))
import discovery


@patch("discovery._activity", new=lambda name: {"working": False})
class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    @patch.dict("os.environ", {"TERN_PANE": "10"})
    @patch("discovery._read")
    def test_scan_lists_blocks_and_filters_exclusions(self, read):
        listing = {"sessions": [{"tabs": [{"number": 8, "blocks": [
            {"id": 10}, {"id": 11}, {"id": 12}]}]}]}
        def fake(*args):
            if args[1] == "ls":
                return json.dumps(listing)
            pane = args[2]
            return json.dumps({"pane": int(pane), "foreground": {
                "name": "claude", "pid": 40 + int(pane), "cwd": str(self.workspace),
                "argv": ["claude"]}}) if args[1] == "process" else "Ready\n"
        read.side_effect = fake
        found = discovery.scan(str(self.workspace), exclude=("11",))
        self.assertEqual([x["name"] for x in found], ["12"])
        self.assertEqual(found[0]["client"], "claude")
        self.assertTrue(found[0]["ready"])

    @patch("discovery._read")
    def test_opencode_native_empty_composer_and_draft(self, read):
        meta = {"pane": 71, "foreground": {"name": "opencode", "program": "opencode", "pid": 99,
                "cwd": str(self.workspace), "argv": ["opencode"]}}
        read.side_effect = [json.dumps(meta), '┃  Ask anything… "Fix broken tests"\n',
                            json.dumps(meta), "tern harmless draft probe\n"]
        empty = discovery.inspect_pane("71", str(self.workspace))
        drafted = discovery.inspect_pane("71", str(self.workspace))
        self.assertTrue(empty["ready"])
        self.assertFalse(drafted["ready"])

    @patch("discovery._read")
    def test_opencode_rejects_ready_draft_and_interrupt_state(self, read):
        meta = {"pane": 73, "foreground": {"name": "opencode", "pid": 101,
                "cwd": str(self.workspace), "argv": ["opencode"]}}
        read.side_effect = [json.dumps(meta), "Ready\n", json.dumps(meta),
                            "┃ Ask anything…\nEsc interrupt\n"]
        self.assertFalse(discovery.inspect_pane("73", str(self.workspace))["ready"])
        result = discovery.inspect_pane("73", str(self.workspace))
        self.assertFalse(result["ready"])

    @patch("discovery._read")
    def test_acp_requires_tern_program_and_exact_typed_client(self, read):
        meta = {"pane": 74, "foreground": {"name": "tern", "program": "tern", "pid": 102,
                "cwd": str(self.workspace), "argv": ["tern", "acp", "--typed=gemini"]}}
        read.side_effect = [json.dumps(meta), "Ready\n"]
        result = discovery.inspect_pane("74", str(self.workspace))
        self.assertEqual(result["client"], "gemini")
        self.assertTrue(result["ready"])
        meta["foreground"]["program"] = "zsh"
        read.side_effect = None
        read.return_value = json.dumps(meta)
        self.assertIsNone(discovery.inspect_pane("74", str(self.workspace)))

    @patch("discovery._read")
    def test_rejects_wrong_workspace_and_unknown_shell(self, read):
        read.return_value = json.dumps({"pane": 72, "foreground": {"name": "zsh",
            "pid": 100, "cwd": str(self.workspace), "argv": ["-l"]}})
        self.assertIsNone(discovery.inspect_pane("72", str(self.workspace)))


if __name__ == "__main__":
    unittest.main()
