"""Read a run without claiming work or sending terminal input."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time


def read(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=5).stdout


def probe(name, workspace):
    """A visible ready prompt is only a hint; never expose the transcript."""
    if not name.isascii() or not name.isdecimal() or str(int(name)) != name:
        return "invalid pane"
    if name == os.getenv("TERN_PANE"):
        return "self"
    try:
        meta = json.loads(read("tern", "process", name, "--json"))
        fg = meta.get("foreground") or {}
        if str(meta.get("pane")) != name or fg.get("name") != "tern":
            return "unconfirmed agent"
        argv = fg.get("argv") or []
        if argv[1:2] != ["acp"] or not fg.get("cwd"):
            return "unknown"
        if Path(fg["cwd"]).resolve() != Path(workspace).resolve():
            return "different workspace"
        client = next((c for c in ("claude", "codex") if "--typed=" + c in argv), None)
        if not client:
            return "unknown"
        view = read("tern", "capture", name, "--surfaces").rstrip()
        tail = view.splitlines()
        if tail and re.fullmatch(
                r"(?:\d+h )?(?:\d+m )?\d+(?:\.\d+)?s"
                r"(?: · (?:[\d.]+[KM]? tok|\$[\d.]+ this turn|[\d.]+ tok/s|\d{1,2}:\d{2}(?: [AP]M)?))*",
                tail[-1]):
            tail.pop()
            if tail[-1:] == ["·"]:
                tail.pop()
        if tail[-1:] == ["Ready"]:
            return f"{client} idle candidate (confirm)"
        return f"{client} unconfirmed"
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        return "unavailable"


def clean(value):
    return " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())


def diagnostic(db, token):
    if not re.fullmatch("[0-9a-f]{32}", token or ""):
        return None
    path = Path(str(Path(db).expanduser().resolve()) + ".attempts") / (token + ".json")
    try:
        record = json.loads(path.read_text())
        if record.get("token") != token or type(record.get("pid")) is not int or record["pid"] <= 0:
            return None
        return f"PID {record['pid']}  START {clean(record.get('started') or 'unknown')}"
    except (OSError, ValueError, AttributeError):
        return None


def render(data, discover=False, db=None):
    lines = [f"{'PAUSED' if data['paused'] else 'ACTIVE'}  {clean(data['workspace'])}",
             "AGENT  KIND  ROLE  STATE"]
    for a in data["agents"]:
        detail = ""
        if discover and a["kind"] == "tern" and a["state"] == "idle":
            detail = "  " + probe(a["name"], data["workspace"])
        lines.append("  ".join(clean(a[k]) for k in ("name", "kind", "role", "state")) + detail)
    lines.append("TASK  ROLE  STATE  OWNER  AGE  DEPENDS ON  SCOPE")
    for t in data["tasks"]:
        state = t["state"] + (" [STALE]" if t["stale"] else "")
        fields = [t["id"], t["role"], state, t["agent"] or "-", f"{int(t['age'])}s",
                  ",".join(t["deps"]) or "-", ",".join(t["scope"])]
        lines.append("  ".join(map(clean, fields)))
        if db and t["state"] == "running":
            process = diagnostic(db, t.get("token"))
            if process:
                lines.append("    " + process)
        if t["evidence"]:
            lines.append("    " + clean(t["evidence"])[:240])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--watch", nargs="?", const=5, type=int, metavar="SECONDS")
    parser.add_argument("--stale", type=int, default=300)
    parser.add_argument("--discover", action="store_true", help="probe registered idle Tern panes")
    args = parser.parse_args()
    if args.stale < 1 or (args.watch is not None and args.watch < 1):
        parser.error("intervals must be positive")
    board = str(Path(__file__).with_name("board.py"))
    try:
        while True:
            if not Path(args.db).is_file():
                parser.error("run database missing")
            raw = read(sys.executable, board, "--db", args.db, "status", "--stale", str(args.stale))
            output = render(json.loads(raw), args.discover, args.db)
            if args.watch and sys.stdout.isatty():
                print("\033[2J\033[H", end="")
            print(output, flush=True)
            if not args.watch:
                break
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(clean(getattr(exc, "stderr", None) or exc))


if __name__ == "__main__":
    main()
