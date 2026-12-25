"""Bind one live board to a coordinator pane and workspace."""
import argparse
import auto
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent


def board(db, *args):
    subprocess.run([sys.executable, HERE / "board.py", "--db", db, *args],
                   stdout=subprocess.DEVNULL, check=True)


def watching(marker):
    if not marker.exists():
        return False
    try:
        with marker.open("r") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False
    return False


def open_view(owner, db, marker):
    if watching(marker):
        return True
    if not owner:
        return False
    marker.touch(mode=0o600)
    try:
        subprocess.run(["tern", "split", owner, "right", "--json", "--cwd",
                        str(Path.cwd()), "--", sys.executable, str(HERE / "dashboard.py"),
                        "--db", str(db), "--watch", "5", "--managed"],
                       check=True, timeout=10, stdout=subprocess.DEVNULL)
        for _ in range(50):
            if watching(marker):
                return True
            time.sleep(0.1)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Dashboard unavailable: {exc}", file=sys.stderr)
    return False


def session(action, owner, root):
    if owner and not (owner.isascii() and owner.isdecimal() and int(owner) > 0):
        raise ValueError("Invalid coordinator pane")
    identity = owner or os.getenv("CODEX_THREAD_ID") or os.getenv("CLAUDE_SESSION_ID")
    if not identity:
        raise ValueError("Provide a session ID via CLAUDE_SESSION_ID outside Tern")
    key = hashlib.sha256(f"{identity}\0{Path.cwd()}".encode()).hexdigest()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    pointer = root / (key + ".active")
    with (root / (key + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if pointer.exists():
            db = Path(pointer.read_text())
            if not db.is_file():
                raise ValueError("Active board missing. Recover the original database first.")
        elif action == "on":
            db = Path(tempfile.mkdtemp(prefix="run.", dir=root)) / "board.sqlite"
            board(db, "init", "--workspace", str(Path.cwd()))
            tmp = pointer.with_suffix(".tmp")
            tmp.write_text(str(db))
            tmp.replace(pointer)
        else:
            return dict(active=False, dashboard=False, db=None)
        marker = db.parent / "dashboard.live"
        if action == "off":
            board(db, "pause")
            marker.unlink(missing_ok=True)
            pointer.unlink()
        visible = open_view(owner, db, marker) if action == "on" else watching(marker)
        if action == "on" and owner:
            try:
                auto.register(db, str(Path.cwd()), [owner])
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                print(f"Check pane registration before dispatch: {exc}", file=sys.stderr)
        return dict(active=action != "off", dashboard=visible, db=str(db))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["on", "status", "off"])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(session(args.action, os.getenv("TERN_PANE"),
                                 Path.home() / ".local/state/tern-orchestrator")))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
