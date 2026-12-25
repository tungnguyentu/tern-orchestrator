import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "tern-orchestrator" / "scripts"

FAKE = """#!/usr/bin/env python3
import json, sys, time
from pathlib import Path
brief = sys.stdin.read().splitlines()[-1]
with open("log", "a") as f:
    print(json.dumps([brief,sys.argv[1:],time.monotonic()]), file=f)
if brief in ('a','b'):
    Path(brief).touch()
    for _ in range(100):
        if Path('a').exists() and Path('b').exists():
            break
        time.sleep(.05)
    else:
        sys.exit(3)
if brief == 'bad':
    print('DONE')
elif brief == 'fail':
    sys.exit(2)
else:
    time.sleep(20 if brief == 'silent' else .7)
    print(json.dumps(dict(status="done", evidence="Checked arithmetic 3+4=7")))
"""


class TestRunner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = self.root / 'work'
        self.workspace.mkdir()
        self.db = str(self.root / 'board.db')
        for kind in ("codex", "claude"):
            cli = self.root / kind
            cli.write_text(FAKE)
            cli.chmod(0o700)
        self.board("init", "--workspace", self.workspace)

    def board(self, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, SCRIPTS/'board.py', '--db', self.db, *args]))

    def drain(self, *args, expected=0):
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ['PATH'])
        p = subprocess.run([sys.executable, SCRIPTS/'run.py', '--db', self.db, *args],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, expected, p.stderr + p.stdout)

    def log(self):
        return [json.loads(line) for line in (self.workspace/'log').read_text().splitlines()]

    def test_parallel_then_verify(self):
        for name in ['a', 'b']:
            self.board('add', name, '--brief', name, '--scope', name)
        self.board('add', 'v', '--brief', 'v', '--role', 'verifier', '--deps', 'a,b')
        self.drain('--jobs', '2')
        a, b, v = self.log()
        self.assertEqual({a[0], b[0]}, {'a', 'b'})
        self.assertGreaterEqual(v[2] - b[2], .7)
        self.assertIn('workspace-write', a[1])
        self.assertIn('read-only', v[1])
        self.assertEqual(v[0], 'v')

    def test_failure_and_invalid(self):
        for name in ['bad', 'fail']:
            self.board('add', name, '--brief', name)
        self.drain('--kind', 'claude', expected=1)
        self.assertEqual([t['state'] for t in self.board('status')['tasks']], ['blocked', 'failed'])
        self.assertIn('--restricted', self.log()[0][1])

    def test_stall_keeps_claim(self):
        self.board('add', 'x', '--brief', 'silent')
        self.drain('--stall', '1', expected=2)
        self.drain(expected=1)
        self.assertEqual(len(self.log()), 1)
        task = self.board('status')['tasks'][0]
        self.assertEqual(task['state'], 'running')
        record = Path(self.db + '.attempts') / (task['token'] + '.json')
        data = json.loads(record.read_text())
        self.assertEqual(set(data), {'pid', 'token', 'started'})
        self.assertEqual(data['token'], task['token'])
        self.assertGreater(data['pid'], 0)
        self.assertTrue(data['started'])
        self.assertEqual(record.stat().st_mode & 0o077, 0)
        self.assertEqual(record.parent.stat().st_mode & 0o077, 0)
