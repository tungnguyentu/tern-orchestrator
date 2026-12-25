#!/usr/bin/env python3
"""Transactional run state for native, Tern and CLI workers."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import time
import unicodedata


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', required=True, type=Path)
    commands = p.add_subparsers(dest='cmd', required=True)
    commands.add_parser('init').add_argument('--workspace', type=Path, required=True)
    add = commands.add_parser('add')
    add.add_argument('id')
    add.add_argument('--brief', required=True)
    add.add_argument('--scope', default='.')
    add.add_argument('--deps', default='')
    reg = commands.add_parser('register')
    reg.add_argument('name')
    reg.add_argument('--kind', choices=['native','tern','codex','claude'], required=True)
    add.add_argument('--role', choices=['worker','verifier'], default='worker')
    reg.add_argument('--role', choices=['worker','verifier','planner'], default='worker')
    commands.add_parser('claim').add_argument('--agent')
    commands.add_parser('heartbeat').add_argument('token')
    finish = commands.add_parser('finish')
    finish.add_argument('token')
    finish.add_argument('--status', choices=['done','failed','blocked'], required=True)
    finish.add_argument('--evidence', required=True)
    commands.add_parser('retry').add_argument('id')
    commands.add_parser('pause')
    commands.add_parser('resume')
    commands.add_parser('status').add_argument('--stale', type=int, default=300)
    return p.parse_args()


def initialize(db, workspace):
    if not workspace.is_dir():
        raise ValueError('Workspace directory does not exist')
    db.execute('CREATE TABLE run(workspace TEXT, paused INTEGER)')
    db.execute('INSERT INTO run VALUES (?,0)', (str(workspace.resolve()),))
    db.execute('CREATE TABLE agents(name TEXT PRIMARY KEY, kind TEXT, role TEXT)')
    db.execute("""CREATE TABLE tasks(
        id TEXT PRIMARY KEY, brief TEXT, scope TEXT, deps TEXT, role TEXT,
        state TEXT DEFAULT 'queued', agent TEXT, token TEXT UNIQUE,
        evidence TEXT DEFAULT '', updated REAL)""")
    db.execute("CREATE UNIQUE INDEX busy ON tasks(agent) WHERE state='running'")
    db.execute('CREATE TABLE attempts(token TEXT PRIMARY KEY, task TEXT, agent TEXT, started REAL, stopped REAL, outcome TEXT, evidence TEXT)')


def snapshot(db, stale):
    workspace, paused = db.execute('SELECT * FROM run').fetchone()
    tasks = []
    busy = set()
    now = time.time()
    for row in db.execute('SELECT * FROM tasks ORDER BY rowid'):
        task = dict(row)
        task['scope'] = json.loads(task['scope'])
        task['deps'] = json.loads(task['deps'])
        task['age'] = max(0, int(now - task.pop('updated')))
        task['stale'] = task['state'] == 'running' and task['age'] >= stale
        if task['state'] == 'running':
            busy.add(task['agent'])
        tasks.append(task)
    agents = [dict(a, state='busy' if a['name'] in busy else 'idle')
              for a in db.execute('SELECT * FROM agents ORDER BY rowid')]
    return dict(workspace=workspace, paused=bool(paused), tasks=tasks, agents=agents)


def scopes(workspace, text):
    root = Path(workspace)
    paths = []
    for item in text.split(','):
        if not item.strip() or any(c in item for c in '*?['):
            raise ValueError('Specify literal file or directory paths')
        path = (root / item.strip()).resolve().relative_to(root)
        paths.append(str(path))
    return paths


def overlaps(a, b):
    # Treat case and Unicode aliases conservatively on macOS.
    def parts(path):
        return Path(unicodedata.normalize('NFC', path.casefold())).parts
    x, y = parts(a), parts(b)
    n = min(len(x), len(y))
    return x[:n] == y[:n]


def claim(db, board, name, now):
    if board['paused']:
        return None
    tasks = board['tasks']
    done = {t['id'] for t in tasks if t['state'] == 'done'}
    locked = [p for t in tasks if t['state'] == 'running' for p in t['scope']]
    for t in tasks:
        if t['state'] != 'queued' or not done.issuperset(t['deps']):
            continue
        if any(overlaps(p, q) for p in t['scope'] for q in locked):
            continue
        for a in board['agents']:
            if name is not None and name != a['name']:
                continue
            if a['state'] != 'idle' or a['role'] != t['role']:
                continue
            token = secrets.token_hex(16)
            db.execute("UPDATE tasks SET state='running', agent=?, token=?, updated=? WHERE id=?",
                       (a['name'], token, now, t['id']))
            db.execute('INSERT INTO attempts(token,task,agent,started) VALUES (?,?,?,?)',
                       (token, t['id'], a['name'], now))
            return dict(id=t['id'], agent=a['name'], token=token, kind=a['kind'],
                        brief=t['brief'], workspace=board['workspace'], role=t['role'], scope=t['scope'])
    return None


def execute(db, a):
    now = time.time()
    if a.cmd == 'init':
        initialize(db, a.workspace)
    elif a.cmd == 'status':
        return snapshot(db, a.stale)
    elif a.cmd in ('pause', 'resume'):
        db.execute('UPDATE run SET paused=?', (a.cmd == 'pause',))
    elif a.cmd == 'register':
        if not a.name.strip():
            raise ValueError('Empty agent')
        if a.role == 'planner' and (a.kind != 'tern' or
                db.execute("SELECT 1 FROM agents WHERE role='planner'").fetchone()):
            raise ValueError('Only one Tern planner may be reserved')
        db.execute('INSERT INTO agents VALUES (?,?,?)', (a.name, a.kind, a.role))
    elif a.cmd == 'add':
        if not a.brief.strip() or not a.id.strip() or ',' in a.id or a.id != a.id.strip():
            raise ValueError('Provide a valid ID and nonempty brief')
        board = snapshot(db, 300)
        paths = scopes(board['workspace'], a.scope)
        deps = [d.strip() for d in a.deps.split(',')] if a.deps else []
        # Backward edges only. Immutable prerequisites make cycles impossible.
        if set(deps) - {t['id'] for t in board['tasks']}:
            raise ValueError('Add all prerequisites first')
        db.execute('INSERT INTO tasks(id,brief,scope,deps,role,updated) VALUES (?,?,?,?,?,?)',
                   (a.id, a.brief, json.dumps(paths), json.dumps(deps), a.role, now))
    elif a.cmd == 'claim':
        return claim(db, snapshot(db, 300), a.agent, now)
    elif a.cmd == 'retry':
        changed = db.execute("""UPDATE tasks SET state='queued', agent=NULL, token=NULL,
            evidence='', updated=? WHERE id=? AND state IN ('failed','blocked')""", (now, a.id))
        if not changed.rowcount:
            raise ValueError('Retry requires a failed or blocked task')
    else:
        changed = db.execute("UPDATE tasks SET updated=? WHERE token=? AND state='running'", (now, a.token))
        if not changed.rowcount:
            raise ValueError('Attempt is not active')
        if a.cmd == 'finish':
            if not a.evidence.strip():
                raise ValueError('Evidence is required')
            db.execute('UPDATE tasks SET state=?, evidence=? WHERE token=?', (a.status, a.evidence, a.token))
            db.execute('UPDATE attempts SET stopped=?, outcome=?, evidence=? WHERE token=?',
                       (now, a.status, a.evidence, a.token))
    return {'ok': True}


def main():
    a = parse()
    os.umask(0o077)
    if a.cmd == 'init':
        a.db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = {'init': 'rwc', 'status': 'ro'}.get(a.cmd, 'rw')
    db = sqlite3.connect(a.db.expanduser().resolve().as_uri() + '?mode=' + mode, uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    with db:
        db.execute('BEGIN' if mode == 'ro' else 'BEGIN IMMEDIATE')
        result = execute(db, a)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (sqlite3.Error, ValueError, OSError) as error:
        sys.exit(str(error))
