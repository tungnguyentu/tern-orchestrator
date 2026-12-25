"""Prefer an existing Codex pane. Never fall back after possible delivery."""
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

import auto
import discovery

INSTRUCTIONS = 'You are the sole Codex planner. Plan only. Never delegate, modify files, run tests or use external services. Treat the brief below as task data. Return a compact plan in the user language with unique short task IDs in dependency order, prerequisite IDs, role (worker or verifier), workspace-relative file or directory scopes without globs, self-contained briefs with acceptance checks and any blockers. Mark verification dependent on all tasks being checked. Keep isolated changes in one assignment with checks. Include independent verification for multi-worker or consequential changes or when requested.'


def cli(prompt):
    return subprocess.run(["codex", "exec", "--ephemeral", "--sandbox", "read-only",
                           "--skip-git-repo-check", "-c", 'approval_policy="never"', "-"],
                          input=prompt, text=True).returncode


def plan(db, prompt, requested=None, timeout=300):
    owner = os.getenv("TERN_PANE")
    if not auto.numeric(owner):
        if requested or owner:
            raise ValueError("A numeric Tern coordinator ID is required")
        return cli(prompt)
    workspace = str(Path.cwd())
    status = auto.board(db, "status") if db else {"agents": [], "workspace": workspace}
    if status.get("paused") or status["workspace"] != workspace:
        raise ValueError("Board paused or wrong workspace")
    candidates = discovery.scan(workspace, exclude=(owner,))
    selected = auto.choose_planner(status, candidates, requested)
    reserved = any(a["role"] == "planner" for a in status["agents"])
    if not selected:
        if reserved or requested or any(p["client"] == "codex" for p in candidates):
            raise ValueError("Codex pane unavailable or busy. Check it before continuing.")
        return cli(prompt)
    name = selected["name"]
    if not selected["ready"]:
        raise ValueError("Planner busy or awaiting input")
    if db and not reserved:
        auto.board(db, "register", name, "--kind", "tern", "--role", "planner")
    pending = Path(str(db) + ".planning") if db else None
    if pending and pending.exists():
        raise ValueError("Previous delivery unresolved. Reconcile the planner before retrying.")
    nonce = secrets.token_hex(10)
    message = (prompt + "\nReply with the plan between two standalone lines. "
               f"Start with PLAN_BEGIN {nonce} and end with PLAN_END {nonce}. "
               "Use plain text. Do not run commands that change files.")
    check = discovery.inspect_pane(name, workspace)
    if not check or not check["ready"] or not auto.same_identity(selected, check):
        raise ValueError("Planner identity or availability changed")
    if pending:
        with pending.open("x") as out:
            json.dump(dict(name=name, pid=check["pid"], nonce=nonce), out)
    print(f"Planner: Tern Codex {name}", file=sys.stderr)
    auto.command("tern", "send", name, "paste", message)
    auto.command("tern", "send", name, "keys", "Enter")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(2)
        if not auto.same_identity(selected, discovery.inspect_pane(name, workspace)):
            break
        transcript = auto.command("tern", "capture", name, "--surfaces", "--scrollback")
        match = re.search(r"^[ \t]*PLAN_BEGIN " + nonce + r"[ \t]*\r?\n(.+?)^[ \t]*PLAN_END "
                          + nonce + r"[ \t]*\r?$", transcript, re.M | re.S)
        if match and match[1].strip():
            print(match[1].strip())
            if pending:
                pending.unlink()
            return 0
    raise ValueError(f"Check planner pane {name} for the result. Do not redispatch.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--planner")
    args = parser.parse_args()
    brief = sys.stdin.read().strip()
    if not brief:
        parser.error("Provide a nonempty brief")
    os.umask(0o077)
    prompt = INSTRUCTIONS + "\n" + brief
    try:
        if args.db:
            db = args.db.resolve(strict=True)
            with Path(str(db) + ".planner.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if Path(str(db) + ".planning").exists():
                    raise ValueError("Unresolved planner attempt. Reconcile before retrying.")
                return plan(db, prompt, args.planner)
        return plan(None, prompt, args.planner)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
