import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'tern-orchestrator' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import auto
import discovery


class TernFlowTests(unittest.TestCase):
    @patch.dict('os.environ', {'TERN_PANE': '10'})
    def test_opencode_register_dispatch_reconcile_and_restart_without_resend(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / 'workspace'
            workspace.mkdir()
            db = root / 'board.sqlite'
            auto.board(db, 'init', '--workspace', workspace)
            auto.board(db, 'add', 'task-1', '--brief', 'Inspect a file', '--scope', '.')

            pane = '71'
            meta = {'pane': 71, 'foreground': {'name': 'opencode', 'program': 'opencode',
                    'pid': 901, 'cwd': str(workspace), 'argv': ['opencode']}}
            surface = ['┃  Ask anything… "Fix broken tests"\n']

            def tern_read(*args):
                if args[1] == 'inspect':
                    return json.dumps({'panes': [{'pane': 71, 'working': False}]})
                if args[1] == 'ls':
                    return json.dumps({'sessions': [{'tabs': [{'blocks': [{'id': 10}, {'id': 71}]}]}]})
                if args[1] == 'process':
                    return json.dumps(meta)
                if args[1] == 'capture':
                    return surface[0]
                raise AssertionError(args)

            sent = []
            real_command = auto.command

            def command(*args):
                if args[:3] == ('tern', 'send', pane):
                    sent.append(args)
                    return ''
                if args[:3] == ('tern', 'capture', pane):
                    return surface[0]
                return real_command(*args)

            with patch.object(discovery, '_read', side_effect=tern_read), \
                    patch.object(auto, 'command', side_effect=command):
                self.assertEqual(auto.register(db, str(workspace), ['10']), [pane])
                self.assertTrue(discovery.inspect_pane(pane, str(workspace))['ready'])
                auto.dispatch_once(db, str(workspace), ['10'])
                self.assertEqual([call[3] for call in sent], ['paste', 'keys'])
                self.assertEqual(sent[1][4], 'Enter')
                brief = sent[0][4]
                nonce = auto.load_state(db)[pane]['nonce']
                self.assertIn(f'TERN_RESULT {nonce} done|blocked|failed', brief)

                task = auto.board(db, 'status')['tasks'][0]
                self.assertEqual(task['state'], 'running')
                surface[0] = f' TERN_RESULT {nonce} done\n EVIDENCE {nonce} inspected target file\n'
                auto.dispatch_once(db, str(workspace), ['10'])
                self.assertEqual(sent, sent[:2])
                task = auto.board(db, 'status')['tasks'][0]
                self.assertEqual((task['state'], task['evidence']), ('done', 'inspected target file'))
                self.assertEqual(auto.load_state(db), {})

                auto.dispatch_once(db, str(workspace), ['10'])
                self.assertEqual(len(sent), 2)


if __name__ == '__main__':
    unittest.main()
