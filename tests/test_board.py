from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1] / 'skills' / 'tern-orchestrator' / 'scripts' / 'board.py'


class BoardTests(unittest.TestCase):
    def call(self, *args, fail=False):
        result = subprocess.run([sys.executable, str(BOARD), '--db', self.db, *args],
                                text=True, capture_output=True)
        if fail:
            self.assertNotEqual(result.returncode, 0, args)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = str(self.root / 'run #1' / 'board')
        self.call('init', '--workspace', str(self.root))
        for agent in ('one', 'two'):
            self.call('register', agent, '--kind', 'native')

    def finish(self, task, state='done', **kwargs):
        self.call('finish', task['token'], '--status', state, '--evidence', 'test result', **kwargs)

    def test_race_and_recovery(self):
        self.call('add', 'A', '--brief', 'modify a')
        with ThreadPoolExecutor(max_workers=5) as pool:
            claims = list(pool.map(lambda _: self.call('claim'), range(5)))
        self.assertEqual(claims.count(None), 4)
        active = next(c for c in claims if c)
        task = self.call('status', '--stale', '0')['tasks'][0]
        self.assertTrue(task['stale'])
        self.assertEqual(active['token'], task['token'])
        self.call('retry', 'A', fail=True)
        self.call('heartbeat', active['token'])
        self.assertIsNone(self.call('claim'))
        self.finish(active, 'blocked')
        self.call('retry', 'A')
        new = self.call('claim')
        self.assertNotEqual(new['token'], active['token'])
        self.finish(active, fail=True)
        self.call('heartbeat', active['token'], fail=True)
        self.finish(new)
        self.call('retry', 'A', fail=True)

    def test_parallel_scopes_and_verification(self):
        self.call('register', 'review', '--kind', 'codex', '--role', 'verifier')
        for key, scope in [('A','src'), ('B','SRC/file'), ('C','src2')]:
            self.call('add', key, '--brief', key, '--scope', scope)
        self.call('add', 'V', '--brief', 'review', '--deps', 'A,B,C', '--role', 'verifier')
        a = self.call('claim', '--agent', 'one')
        self.assertIsNone(self.call('claim', '--agent', 'one'))
        c = self.call('claim')
        self.assertEqual([a['id'], c['id']], ['A','C'])
        self.finish(c)
        self.assertIsNone(self.call('claim'))
        self.call('pause')
        self.finish(a)
        self.assertIsNone(self.call('claim'))
        self.call('resume')
        self.assertIsNone(self.call('claim', '--agent', 'review'))
        self.finish(self.call('claim'))
        self.assertIsNone(self.call('claim', '--agent', 'one'))
        self.assertEqual(self.call('claim')['agent'], 'review')

    def test_invalid_inputs(self):
        self.call('init', '--workspace', str(self.root), fail=True)
        self.call('register', 'one', '--kind', 'native', '--role', 'verifier', fail=True)
        for args in [('--deps','unknown'), ('--deps','A'), ('--scope','../x'), ('--scope','src/*')]:
            self.call('add', 'A', '--brief', 'write', *args, fail=True)
        self.call('add', 'A', '--brief', 'write')
        self.call('add', 'A', '--brief', 'write', fail=True)


if __name__ == '__main__':
    unittest.main()
