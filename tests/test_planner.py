import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

S = Path(__file__).resolve().parents[1] / 'skills/tern-orchestrator/scripts'
sys.path.insert(0, str(S))
import auto
import discovery
import planner


@patch.dict('os.environ', {'TERN_PANE': '10'})
class RoutingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'board.sqlite'
        self.cwd = str(Path.cwd())
        auto.board(self.db, 'init', '--workspace', self.cwd)
        self.activity = {'working': False, 'quiet_ms': 9000}
        self.screen = ('Codex\n2.18.0\nEsc stops a turn · /agent switches agents\n'
                       '- Some change\nCodex could not update marketplace X\nfatal: early EOF')

    def read(self, *args):
        if args[0] == 'pgrep':
            return '42\n43'
        if args[0] == 'ps':
            return '42 22 serena\n43 22 /Applications/Tern.app/Contents/MacOS/tern acp --typed=claude'
        if args[1] == 'ls':
            return json.dumps({'sessions': [{'tabs': [{'blocks': [{'id': i} for i in (10,11,12)]}]}]})
        if args[1] == 'inspect':
            return json.dumps({'panes': [dict(self.activity, pane=i) for i in (11,12)]})
        i = int(args[2])
        if args[1] == 'capture':
            return self.screen if i == 11 else 'Claude Code\nEsc stops a turn · /agent switches agents'
        fg = dict(pid=21, name='tern', argv=['tern','acp','--typed=codex'], cwd=self.cwd)
        if i == 12:
            fg.update(pid=22, name='bash', argv=['bash', str(Path.home()/'.local/bin/cc-launch')])
        return json.dumps({'pane': i, 'foreground': fg})

    def test_roles_and_busy(self):
        with patch.object(discovery, '_read', self.read):
            auto.register(self.db, self.cwd, ['10'])
            self.assertEqual([(a['name'],a['role']) for a in auto.board(self.db,'status')['agents']],
                             [('11','planner'),('12','worker')])
            auto.board(self.db,'add','W','--brief','test')
            self.assertEqual(auto.board(self.db,'claim')['agent'], '12')
            self.activity['working'] = True
            self.assertFalse(any(p['ready'] for p in discovery.scan(self.cwd)))
            with patch.object(planner,'cli') as cli, self.assertRaises(ValueError):
                planner.plan(self.db, 'test')
            cli.assert_not_called()
            self.activity['working'] = False
            self.screen += '\nApprove?'
            self.assertFalse(discovery.inspect_pane('11', self.cwd)['ready'])

    def test_use_pane_once(self):
        original = auto.command
        sent = []
        def command(*args):
            if args[0] != 'tern':
                return original(*args)
            if args[1] == 'send':
                sent.append(args)
                return ''
            return 'PLAN_BEGIN abc\nT1 inspect\nPLAN_END abc'
        with patch.object(discovery,'_read', self.read), patch.object(auto,'command',command), \
             patch.object(planner.secrets,'token_hex',return_value='abc'), patch.object(planner.time,'sleep'), \
             patch.object(planner,'cli') as cli:
            self.assertEqual(planner.plan(self.db, 'test'), 0)
            cli.assert_not_called()
            self.assertEqual([x[2:4] for x in sent], [('11','paste'),('11','keys')])
