#!/usr/bin/env python3
"""Register eligible Tern panes and optionally dispatch ready board work."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

import discovery


def command(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=10).stdout


def board(db, *args):
    return json.loads(command(sys.executable, str(Path(__file__).with_name('board.py')),
                              '--db', str(db), *map(str, args)))


def numeric(name):
    return isinstance(name, str) and name.isascii() and name.isdecimal() and str(int(name)) == name


def safe(inspected, pane, workspace):
    return bool(inspected and inspected.get('name') == pane and inspected.get('ready') is True
                and inspected.get('client') and inspected.get('pid'))


def same_identity(candidate, inspected):
    return bool(inspected and candidate.get('client') == inspected.get('client')
                and type(candidate.get('pid')) is int and candidate['pid'] > 0
                and candidate['pid'] == inspected.get('pid'))


def capture_text(item):
    try:
        return command('tern', 'capture', str(item['name']), '--surfaces')
    except (KeyError, OSError, subprocess.SubprocessError):
        return ''


def state_path(db):
    return Path(str(Path(db).expanduser().resolve()) + '.auto.json')


def load_state(db):
    try:
        value = json.loads(state_path(db).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(db, state):
    path = state_path(db)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(state))
    os.chmod(temp, 0o600)
    temp.replace(path)


def choose_planner(status, candidates, requested=None):
    reserved = next((a["name"] for a in status["agents"] if a["role"] == "planner"), None)
    if reserved and requested and requested != reserved:
        raise ValueError("A different planner is already reserved")
    taken = {a["name"] for a in status["agents"] if a["role"] != "planner"}
    options = [p for p in candidates if p["client"] == "codex" and p["name"] not in taken]
    target = reserved or requested
    if target:
        return next((p for p in options if p["name"] == target), None)
    return next((p for p in options if p["ready"]), None)


def register(db, workspace, excluded):
    status = board(db, 'status')
    known = {a['name'] for a in status['agents']}
    candidates = discovery.scan(workspace, exclude=tuple(excluded))
    planner = choose_planner(status, candidates)
    added = []
    for candidate in candidates:
        name = candidate.get('name')
        if not numeric(name) or name in excluded or name == os.getenv('TERN_PANE') or not candidate.get('ready'):
            continue
        check = discovery.inspect_pane(name, workspace, exclude=tuple(excluded))
        if not safe(check, name, workspace) or not same_identity(candidate, check):
            continue
        if name not in known:
            role = 'worker'
            if candidate['client'] == 'codex':
                if not planner or name != planner['name']:
                    continue
                role = 'planner'
            board(db, 'register', name, '--kind', 'tern', '--role', role)
            known.add(name)
            added.append(name)
    return added


def dispatch_once(db, workspace, excluded, jobs_limit=2):
    """Claim/send at most once per pane. Delivery ambiguity remains recorded and held."""
    status = board(db, 'status')
    state = load_state(db)
    # Reconcile only exact protocol lines from the same live pane identity and active claim.
    for name, attempt in list(state.items()):
        check = discovery.inspect_pane(name, workspace, exclude=tuple(excluded))
        task = next((t for t in status['tasks'] if t['id'] == attempt.get('task')), None)
        if (not check or check.get('name') != name or check.get('pid') != attempt.get('pid')
                or check.get('client') != attempt.get('client') or not task
                or task['state'] != 'running' or task['token'] != attempt.get('token')):
            if not task or task['state'] != 'running' or task.get('token') != attempt.get('token'):
                del state[name]
                save_state(db, state)
            continue
        check['name'] = name
        output = capture_text(check)
        match = re.search(r'^\s*TERN_RESULT ' + re.escape(attempt['nonce']) + r' (done|blocked|failed)\s*\n\s*EVIDENCE ' + re.escape(attempt['nonce']) + r' ([^\r\n]{1,500})\s*$', output, re.M)
        if match:
            board(db, 'finish', attempt['token'], '--status', match.group(1), '--evidence', match.group(2))
            del state[name]
            save_state(db, state)
    if status['paused']:
        return
    active_auto = len(state)
    for agent in board(db, 'status')['agents']:
        if active_auto >= jobs_limit:
            break
        name = agent['name']
        if agent['kind'] != 'tern' or agent['role'] != 'worker' or agent['state'] != 'idle' or name in excluded or not numeric(name) or name in state:
            continue
        check = discovery.inspect_pane(name, workspace, exclude=tuple(excluded))
        if not safe(check, name, workspace):
            continue
        claim = board(db, 'claim', '--agent', name)
        if not claim:
            continue
        nonce = secrets.token_hex(12)
        brief = (f"Task {claim['id']}\nWorkspace: {workspace}\nScope: {', '.join(claim['scope'])}\n"
                 f"{claim['brief']}\nExecute directly without delegation. Report status and evidence. Finish with exactly these two lines, replacing placeholders:\n"
                 f"TERN_RESULT {nonce} done|blocked|failed\nEVIDENCE {nonce} concise evidence (max 70 chars)")
        # Record before send so restart never blindly repeats an uncertain send.
        state[name] = {'token': claim['token'], 'task': claim['id'], 'nonce': nonce, 'sent': False,
                       'pid': check['pid'], 'client': check['client']}
        save_state(db, state)
        active_auto += 1
        try:
            # Recheck immediately before input. Candidate metadata is never enough.
            check = discovery.inspect_pane(name, workspace, exclude=tuple(excluded))
            if not safe(check, name, workspace) or not same_identity(state[name], check):
                continue
            command('tern', 'send', name, 'paste', brief)
            # Once paste may have reached the pane, mark ambiguous before Enter.
            state[name]['sent'] = 'ambiguous'
            save_state(db, state)
            command('tern', 'send', name, 'keys', 'Enter')
            state[name]['sent'] = True
            save_state(db, state)
        except (OSError, subprocess.SubprocessError):
            # Keep claim and nonce held for explicit reconciliation; never resend automatically.
            state[name]['sent'] = 'ambiguous'
            save_state(db, state)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', required=True, type=Path)
    p.add_argument('--exclude', action='append', default=[])
    p.add_argument('--self', dest='self_id')
    p.add_argument('--watch', type=int)
    p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--idle-timeout', type=int, default=60)
    p.add_argument('--dispatch', action='store_true')
    a = p.parse_args()
    self_id = a.self_id or os.getenv('TERN_PANE')
    if not numeric(self_id):
        p.error('self identity required: set TERN_PANE or pass --self numeric-id')
    os.environ["TERN_PANE"] = self_id
    if (a.watch is not None and a.watch < 1) or a.jobs < 1 or a.idle_timeout < 1:
        p.error('--watch, --jobs, and --idle-timeout must be positive')
    excluded = list(dict.fromkeys([*a.exclude, self_id]))
    try:
        lock_path = Path(str(a.db.expanduser().resolve()) + '.auto.lock')
        lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with lock_path.open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                p.error('another automatic scheduler owns this board')
            idle_since = None
            while True:
                status = board(a.db, 'status')
                added = register(a.db, status['workspace'], excluded)
                if a.dispatch:
                    dispatch_once(a.db, status['workspace'], excluded, a.jobs)
                print(json.dumps({'registered': added, 'dispatch': bool(a.dispatch)}), flush=True)
                if a.watch is None:
                    break
                current = board(a.db, 'status')
                state = load_state(a.db)
                auto_running = bool(state)
                if current['paused'] and not auto_running:
                    break
                done = {t['id'] for t in current['tasks'] if t['state'] == 'done'}
                possible = any(t['role'] == 'worker' and t['state'] == 'queued' and set(t['deps']).issubset(done) for t in current['tasks'])
                running = any(t['role'] == 'worker' and t['state'] == 'running' for t in current['tasks'])
                if not possible and not running:
                    break
                if possible and not auto_running:
                    idle_since = idle_since or time.monotonic()
                    if time.monotonic() - idle_since >= a.idle_timeout:
                        break
                else:
                    idle_since = None
                time.sleep(a.watch)
    except KeyboardInterrupt:
        return

if __name__ == '__main__':
    main()
