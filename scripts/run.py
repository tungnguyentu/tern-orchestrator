"""Drain ready board tasks with a bounded pool of short-lived CLI agents."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

BOARD = Path(__file__).with_name("board.py")


def record_attempt(db, token, pid):
    """Private recovery hint only. PID reuse or missing records never release claims."""
    directory = Path(db + ".attempts")
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe attempt directory. Reconcile running claims.")
    try:
        started = subprocess.check_output(
            ["/bin/ps", "-p", str(pid), "-o", "lstart="],
            text=True, env=dict(os.environ, LC_ALL="C"), timeout=3,
            stderr=subprocess.DEVNULL).strip() or None
    except (OSError, subprocess.SubprocessError):
        started = None
    if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        raise ValueError("Invalid attempt token")
    with tempfile.NamedTemporaryFile("w", dir=directory, delete=False) as out:
        json.dump({"token": token, "pid": pid, "started": started}, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, directory / (token + ".json"))


def command(kind, role):
    verify = role == "verifier"
    if kind == "codex":
        return ["codex", "exec", "--ignore-user-config", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only" if verify else "workspace-write",
                "-c", 'approval_policy="never"', "-"]
    return ["claude", "-p", "--restricted", "--strict-mcp-config",
            "--permission-mode", "manual", "--permission-prompts", "none",
            "--no-session-persistence", "--tools",
            "Read,Glob,Grep" if verify else "Read,Glob,Grep,Edit,Write"]


def prompt(task):
    return (f"Execute directly as {task['role']} for task {task['id']}. "
            "Never delegate or activate orchestration. Only work within the stated scope. "
            "Verifier must never modify anything. No deployments or external actions. "
            "Return only a JSON object with status (done, blocked or failed) and evidence "
            "(string of concrete checks and outcomes or a specific blocker). "
            "Use blocked for missing permissions or unavailable checks.\n"
            f"Workspace: {task['workspace']}\nScope: {task['scope']}\n{task['brief']}")


class Job:
    def __init__(self, task):
        self.task = task
        self.output = tempfile.TemporaryFile()
        self.errors = tempfile.TemporaryFile()
        self.last = self.beat = time.monotonic()
        self.size = 0
        with tempfile.TemporaryFile() as brief:
            brief.write(prompt(task).encode())
            brief.seek(0)
            self.proc = subprocess.Popen(command(task["kind"], task["role"]),
                                         cwd=task["workspace"], start_new_session=True,
                                         stdin=brief, stdout=self.output, stderr=self.errors)

    def close(self):
        if self.proc.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                    self.proc.wait(timeout=3)
                    break
                except ProcessLookupError:
                    break
                except subprocess.TimeoutExpired:
                    continue
        self.output.close()
        self.errors.close()

    def result(self):
        if self.proc.returncode:
            return "failed", f"{self.task['kind']} exited {self.proc.returncode}. Inspect workspace before retry."
        self.output.seek(0)
        try:
            report = json.loads(self.output.read(65537))
            state = report["status"]
            evidence = report["evidence"]
            if (state in ("done", "blocked", "failed") and isinstance(evidence, str)
                    and 8 <= len(evidence.strip()) <= 16000 and "\0" not in evidence):
                return state, evidence.strip()
        except (ValueError, KeyError, TypeError):
            pass
        return "blocked", "Missing valid JSON report or concrete evidence. Inspect changes before retry."

    def check(self, board, stall):
        token = self.task["token"]
        if self.proc.poll() is not None:
            status, evidence = self.result()
            board("finish", token, "--status", status, "--evidence=" + evidence)
            print(self.task["id"], status, flush=True)
            return True
        now = time.monotonic()
        size = sum(os.fstat(f.fileno()).st_size for f in (self.output, self.errors))
        if size != self.size:
            self.size, self.last = size, now
            if now - self.beat >= 10:
                board("heartbeat", token)
                self.beat = now
        if now - self.last >= stall:
            raise TimeoutError(f"{self.task['id']} silent for {stall}s. Reconcile running claims.")
        return False


def drain(args):
    def board(*parts):
        raw = subprocess.check_output([sys.executable, str(BOARD), "--db", args.db, *parts])
        return json.loads(raw)

    jobs = {}
    try:
        while True:
            for name, job in list(jobs.items()):
                if job.check(board, args.stall):
                    job.close()
                    del jobs[name]
            snapshot = board("status")
            agents = {a["name"]: a for a in snapshot["agents"]}
            tasks = snapshot["tasks"]
            if not snapshot["paused"]:
                for role in ("verifier", "worker"):
                    if not any(t["role"] == role and t["state"] == "queued" for t in tasks):
                        continue
                    for index in range(args.jobs):
                        if len(jobs) >= args.jobs:
                            break
                        name = f"auto-{args.kind}-{role}-{index}"
                        if name in agents:
                            agent = agents[name]
                            if (agent["kind"], agent["role"]) != (args.kind, role):
                                raise ValueError(f"Agent name collision: {name}")
                            if agent["state"] != "idle":
                                continue
                        else:
                            board("register", name, "--kind", args.kind, "--role", role)
                        task = board("claim", "--agent", name)
                        if not task:
                            break
                        print(task["id"], name, flush=True)
                        try:
                            jobs[name] = Job(task)
                        except OSError as exc:
                            board("finish", task["token"], "--status", "failed",
                                  "--evidence", f"Could not start {args.kind}: {exc}")
                            raise
                        record_attempt(args.db, task["token"], jobs[name].proc.pid)
            if not jobs:
                return int(any(t["state"] != "done" for t in tasks))
            time.sleep(0.5)
    finally:
        for job in jobs.values():
            job.close()


def interrupt(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--kind", choices=["codex", "claude"], default="codex")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--stall", type=int, default=300, help="seconds without CLI output")
    args = parser.parse_args()
    if args.stall < 1:
        parser.error("--stall must be positive")
    signal.signal(signal.SIGTERM, interrupt)
    try:
        args.db = str(Path(args.db).expanduser().resolve(strict=True))
        with open(args.db + ".runner.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return drain(args)
    except KeyboardInterrupt:
        print("Interrupted. Reconcile running claims before retry.", file=sys.stderr)
        return 130
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
