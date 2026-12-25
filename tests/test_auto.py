import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'tern-orchestrator' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import auto


class AutoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.workspace = self.root / 'work'
        self.workspace.mkdir()
        self.db = self.root / 'board.sqlite'
        auto.board(self.db, 'init', '--workspace', self.workspace)

    @patch.dict('os.environ', {'TERN_PANE': '10'})
    @patch.object(auto.discovery, 'scan')
    @patch.object(auto.discovery, 'inspect_pane')
    def test_registers_only_rechecked_same_workspace_worker(self, inspect, scan):
        scan.return_value = [
            dict(name='11', client='codex', ready=True, pid=111, reason='ready'),
            dict(name='12', client='claude', ready=True, pid=112, reason='ready'),
            dict(name='10', client='codex', ready=True, pid=110, reason='ready'),
        ]
        inspect.side_effect = [
            dict(name='11', client='codex', ready=True, pid=111, workspace=str(self.workspace)),
            dict(name='12', client='claude', ready=True, pid=999, workspace=str(self.workspace)),
        ]
        self.assertEqual(auto.register(self.db, str(self.workspace), ['10']), ['11'])
        self.assertEqual([a['name'] for a in auto.board(self.db, 'status')['agents']], ['11'])
        scan.assert_called_once_with(str(self.workspace), exclude=('10',))

    @patch.object(auto.discovery, 'inspect_pane')
    def test_paused_board_does_not_claim(self, inspect):
        auto.board(self.db, 'register', '11', '--kind', 'tern')
        auto.board(self.db, 'add', 'A', '--brief', 'do it')
        auto.board(self.db, 'pause')
        auto.dispatch_once(self.db, str(self.workspace), ['10'])
        self.assertEqual(auto.board(self.db, 'status')['tasks'][0]['state'], 'queued')
        inspect.assert_not_called()

    @patch.object(auto.discovery, 'inspect_pane')
    def test_dispatch_records_nonce_and_never_resends_ambiguous_input(self, inspect):
        auto.board(self.db, 'register', '11', '--kind', 'tern')
        auto.board(self.db, 'add', 'A', '--brief', 'implement feature')
        inspect.return_value = dict(name='11', client='codex', ready=True, pid=111)
        original = auto.command
        sent = []
        def fake_command(*args):
            if args[0] == 'tern':
                sent.append(args)
                return ''
            return original(*args)
        with patch.object(auto, 'command', side_effect=fake_command):
            auto.dispatch_once(self.db, str(self.workspace), ['10'])
            first_calls = len(sent)
            self.assertEqual(first_calls, 2)
            task = auto.board(self.db, 'status')['tasks'][0]
            self.assertEqual(task['state'], 'running')
            state = auto.load_state(self.db)['11']
            self.assertEqual(state['sent'], True)
            self.assertEqual(state['task'], 'A')
            self.assertNotIn(state['nonce'], sent[0])
            auto.dispatch_once(self.db, str(self.workspace), ['10'])
            self.assertEqual(sum(1 for call in sent if call[1:3] == ('send', '11')), first_calls)

    @patch.object(auto.discovery, 'inspect_pane')
    def test_no_self_fails_closed(self, inspect):
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(SystemExit):
            auto.main()
        inspect.assert_not_called()


if __name__ == '__main__':
    unittest.main()
