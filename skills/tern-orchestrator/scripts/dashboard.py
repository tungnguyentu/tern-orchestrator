"""Read a run without claiming work or sending terminal input."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unicodedata
import discovery
from board import overlaps


def read(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=5).stdout


def probe(name, workspace):
    """A visible ready prompt is only a hint; never expose the transcript."""
    if not name.isascii() or not name.isdecimal() or str(int(name)) != name:
        return "invalid pane"
    if name == os.getenv("TERN_PANE"):
        return "self"
    item = discovery.inspect_pane(name, workspace)
    if not item:
        return "unconfirmed agent"
    return item["client"] + (" idle candidate (confirm)" if item["ready"] else " unconfirmed")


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


CLIENTS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode",
           "gemini": "Gemini", "pi": "Pi"}
MARKS = {"done": "✓", "running": "●", "STALE": "!", "ready": "▸", "waiting": "○",
         "failed": "✗", "blocked": "✗"}
COLORS = {"title": "1", "head": "1;36", "dim": "2", "done": "32", "running": "1;34",
          "STALE": "1;33", "ready": "36", "waiting": "33", "failed": "1;31", "blocked": "1;31"}
GAP = "  "


def char_width(char):
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def text_width(text):
    return sum(map(char_width, text))


def take(text, width):
    """Longest prefix that fits, keeping combining marks with their letter."""
    used = 0
    for i, char in enumerate(text):
        used += char_width(char)
        if used > width:
            return text[:i]
    return text


def clip(text, width):
    if text_width(text) <= width:
        return text
    return take(text, width - 1).rstrip() + "…" if width > 0 else ""


def pad(text, width):
    text = clip(text, width)
    return text + " " * (width - text_width(text))


def clip_path(path, width):
    """Drop leading folders first, because the end of a path identifies it."""
    if text_width(path) <= width:
        return path
    parts = path.split("/")
    for i in range(1, len(parts)):
        short = "…/" + "/".join(parts[i:])
        if text_width(short) <= width:
            return short
    return clip("…/" + parts[-1], width)


def scope_line(scopes, width):
    scopes = ["entire workspace" if s == "." else s for s in scopes]
    for count in range(len(scopes), 0, -1):
        more = f" +{len(scopes) - count} more" if count < len(scopes) else ""
        text = ", ".join(scopes[:count]) + more
        if text_width(text) <= width:
            return text
    return clip_path(scopes[0], width - text_width(more)) + more if scopes else "-"


def wrap(text, width, limit=None):
    """Wrap at spaces, then at slashes. Split a name only if it exceeds a line."""
    lines = [""]
    for word in text.split():
        joined = f"{lines[-1]} {word}".strip()
        if text_width(joined) <= width:
            lines[-1] = joined
            continue
        if lines[-1]:
            lines.append("")
        for piece in [word] if text_width(word) <= width else re.findall(r"[^/]*/|[^/]+", word):
            if lines[-1] and text_width(lines[-1] + piece) > width:
                lines.append("")
            while text_width(piece) > width:
                head = take(piece, width) or piece[0]
                lines[-1] = head
                lines.append("")
                piece = piece[len(head):]
            lines[-1] += piece
    if limit and len(lines) > limit:
        lines = lines[:limit - 1] + [take(lines[limit - 1], width - 1).rstrip() + "…"]
    return lines


def duration(seconds):
    seconds = max(0, int(seconds))
    days, hours, minutes = seconds // 86400, seconds // 3600 % 24, seconds // 60 % 60
    if days:
        return f"{days}d {hours:02}h"
    if hours:
        return f"{hours}h {minutes:02}m"
    return f"{minutes}m {seconds % 60:02}s" if minutes else f"{seconds}s"


def identify(names, known):
    """Update client names from process metadata. A failed lookup keeps the last answer."""
    def lookup(name):
        try:
            meta = json.loads(read("tern", "process", name, "--json"))
            return name, discovery._client(discovery._unwrap(meta.get("foreground") or {}))
        except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
            return name, known.get(name)
    if names:
        with ThreadPoolExecutor(8) as pool:
            known.update(pool.map(lookup, names))
    return known


def labels(agents, clients):
    """Map each registered name to a short label that stays unique on this board."""
    names = [a["name"] for a in agents]
    panes = [n for n in names if n.isascii() and n.isdecimal()]
    size = next((n for n in range(4, 40) if len({p[-n:] for p in panes}) == len(set(panes))), 40)
    result = {}
    for a in agents:
        name, kind = a["name"], a["kind"]
        client = CLIENTS.get(clients.get(name) or kind)
        if name in panes:
            result[name] = f"{client or 'Pane'} #{name[-size:]}"
        else:
            short = name.removeprefix(f"auto-{kind}-")
            result[name] = clean(f"{client} {short}" if client else name)
    shown = list(result.values())
    return {n: label if shown.count(label) == 1 else clean(n) for n, label in result.items()}


def scope_holders(task, tasks):
    """Running tasks whose scope stops the board from assigning this queued task."""
    if task["state"] != "queued":
        return []
    return [t["id"] for t in tasks if t["state"] == "running"
            and any(overlaps(p, q) for p in task["scope"] for q in t["scope"])]


def task_state(task, states, holders):
    if task["state"] == "running":
        return "STALE" if task["stale"] else "running"
    if task["state"] != "queued":
        return task["state"]
    return "waiting" if holders or any(states.get(d) != "done" for d in task["deps"]) else "ready"


def task_title(task):
    # Worker briefs open with this standing instruction. It says nothing about the task.
    return re.sub(r"^(?:Execute|Work) directly[^.]*delegat\w*\.\s*", "",
                  clean(task.get("brief") or ""), flags=re.I)


def collect(data, discover=False, db=None, clients=None):
    """Read everything outside the board once, so a resize can redraw without new scans."""
    clients = dict(clients or {})
    view = dict(data, hints={}, found=[], processes={}, planning=None)
    if discover:
        for a in data["agents"]:
            if a["kind"] == "tern" and a["state"] == "idle" and a["role"] != "planner":
                view["hints"][a["name"]] = probe(a["name"], data["workspace"])
        view["found"] = discovery.scan(data["workspace"], exclude=[a["name"] for a in data["agents"]])
        clients.update((i["name"], i["client"]) for i in view["found"])
    if db:
        for t in data["tasks"]:
            if t["state"] == "running":
                view["processes"][t["id"]] = diagnostic(db, t.get("token"))
        try:
            view["planning"] = json.loads(Path(str(db) + ".planning").read_text()).get("name")
        except (OSError, ValueError, AttributeError):
            pass
    view["clients"] = clients
    return view


def table(columns, rows, width):
    """Rows are (style, cells). The last column takes the space that is left."""
    sizes = [min(cap, max(text_width(x) for x in [head, *(cells[i] for _, cells in rows)]))
             for i, (head, cap) in enumerate(columns[:-1])]
    sizes.append(max(1, width - sum(sizes) - len(GAP) * len(sizes)))
    yield "dim", GAP.join(map(pad, [head for head, _ in columns], sizes)).rstrip()
    for style, cells in rows:
        yield style, GAP.join(map(pad, cells, sizes)).rstrip()


def overview(view, states, width, clock):
    head = f"{'PAUSED' if view['paused'] else 'ACTIVE'}  {clean(Path(view['workspace']).name or '/')}"
    if clock:
        head = pad(head, width - len(clock) - 2) + GAP + clock
    yield "title", head
    yield "dim", clip_path(clean(view["workspace"]), width)
    total, count = len(states), Counter(states.values())
    if not total:
        return
    size = max(10, min(40, width - 24))
    filled = size * count["done"] // total
    yield None, f"{'█' * filled}{'░' * (size - filled)}  {count['done']}/{total} done"
    parts = [f"{MARKS[s]} {count[s]} {s}" for s in
             ("failed", "blocked", "STALE", "running", "ready", "waiting") if count[s]]
    if parts:
        line = parts[0]
        for part in parts[1:]:
            if text_width(line + "   " + part) > width:
                yield None, line
                line = part
            else:
                line += "   " + part
        yield None, line


def agent_section(view, names, width, full, fold):
    yield "head", "AGENTS"
    if not view["agents"]:
        yield None, "  No agents registered yet"
        return
    active = {t["agent"]: t for t in view["tasks"] if t["state"] == "running"}
    rows, idle = [], []
    for a in view["agents"]:
        task, state, note = active.get(a["name"]), a["state"], view["hints"].get(a["name"], "-")
        if task:
            note = clean(task["id"]) + (f"  {task_title(task)}" if width >= 64 else "")
        elif a["name"] == view["planning"]:
            state, note = "planning", "Plan requested, no result recorded yet"
        elif fold >= 3 and state == "idle":
            idle.append(names[a["name"]])
            continue
        rows.append(("running" if state != "idle" else None,
                     ["  " + names[a["name"]], clean(a["role"]), clean(state), note]))
    if rows:
        yield from table([("  NAME", max(16, width // 3)), ("ROLE", 8), ("STATE", 8), ("TASK", 0)],
                         rows, width)
    if idle:
        yield "dim", f"  {len(idle)} idle: " + ", ".join(idle)
    if full:
        for a in view["agents"]:
            if names[a["name"]] != clean(a["name"]):
                yield "dim", f"  {names[a['name']]} = {clean(a['kind'])} {clean(a['name'])}"


def task_section(view, names, states, holders, width, full, fold):
    """fold 0 shows all details, 1 trims finished tasks, 2 folds them, 3 leaves rows only."""
    yield "head", "TASKS"
    if not view["tasks"]:
        yield None, "  Waiting for the first task"
        return
    wide = width >= 64
    folded = [t for t in view["tasks"] if fold >= 2 and states[t["id"]] == "done"]
    shown = [t for t in view["tasks"] if t not in folded]
    if folded:
        yield "done", clip(f"✓ {len(folded)} done: " + ", ".join(clean(t["id"]) for t in folded), width)
    if not shown:
        return
    deps = {}
    rows = []
    for t in shown:
        # What blocks the task comes first, so clipping hides finished prerequisites before it.
        marks = {"done": "✓", "failed": "✗", "blocked": "✗"}
        needs = [clean(d) + marks.get(states.get(d), "") for d in t["deps"]]
        finished = [n for n, d in zip(needs, t["deps"]) if states.get(d) == "done"]
        held = ["scope:" + clean(h) for h in holders[t["id"]] if h not in t["deps"]]
        deps[t["id"]] = " ".join([n for n in needs if n not in finished] + held + finished) or "-"
        state = states[t["id"]]
        cells = [f"{MARKS.get(state, '?')} {clean(t['id'])}", state]
        if wide:
            cells += [clean(t["role"]), names.get(t["agent"], clean(t["agent"] or "-"))]
        rows.append((state, cells + [duration(t["age"]), deps[t["id"]]]))
    columns = [("  ID", max(10, width // 5)), ("STATE", 8)]
    if wide:
        columns += [("ROLE", 8), ("AGENT", width // 4)]
    columns += [("UPDATED", 7), ("DEPENDS ON", 0)]
    head, *body = table(columns, rows, width)
    yield head
    for t, row in zip(shown, body):
        yield row
        details = []
        if not wide and t["agent"]:
            details.append(("agent", names.get(t["agent"], clean(t["agent"])), 1))
        if clean(t["id"]) not in row[1]:
            details.append(("id", clean(t["id"]), None))
        if deps[t["id"]] not in row[1]:
            details.append(("needs", deps[t["id"]], None))
        if full and not wide:
            details.append(("role", clean(t["role"]), None))
        trimmed = fold >= 3 or (fold and states[t["id"]] == "done")
        if not trimmed:
            if task_title(t):
                details.append(("task", clip(task_title(t), 240), None if full else 1))
            scopes = [clean(s) for s in t["scope"]]
            details.append(("scope", ", ".join("entire workspace" if s == "." else s for s in scopes)
                            if full else scope_line(scopes, width - 12), None))
            if view["processes"].get(t["id"]):
                details.append(("proc", view["processes"][t["id"]], None))
            if t["evidence"]:
                details.append(("result", clip(clean(t["evidence"]), 240), None if full else 2))
        for name, text, limit in details:
            for i, line in enumerate(wrap(text, width - 12, limit)):
                yield "dim", f"    {name if not i else '':<6}  {line}"


def found_section(view, names, width):
    if view["found"]:
        yield None, ""
        yield "head", "DISCOVERED, NOT REGISTERED"
        yield from table([("  NAME", max(16, width // 3)), ("PID", 8), ("STATE", 0)],
                         [(None, ["  " + names[i["name"]], str(i["pid"]),
                                  "ready candidate" if i["ready"] else clean(i["reason"])])
                          for i in view["found"]], width)


def layout(view, width=80, rows=None, full=True, clock=""):
    """Return (style, text) lines. With rows, fold finished work until the view fits."""
    width = max(20, width)
    raw = {t["id"]: t["state"] for t in view["tasks"]}
    holders = {t["id"]: scope_holders(t, view["tasks"]) for t in view["tasks"]}
    states = {t["id"]: task_state(t, raw, holders[t["id"]]) for t in view["tasks"]}
    names = labels(view["agents"] + [dict(name=i["name"], kind="tern") for i in view["found"]],
                   view["clients"])
    for fold in range(4 if rows else 1):
        lines = [*overview(view, states, width, clock), (None, ""),
                 *agent_section(view, names, width, full, fold), *found_section(view, names, width),
                 (None, ""), *task_section(view, names, states, holders, width, full, fold)]
        if not rows or len(lines) <= rows:
            break
    else:
        keep = max(1, rows - 1)
        lines = lines[:keep] + [("dim", f"… {len(lines) - keep} more lines. Enlarge the pane.")]
    return [(style, clip(text, width)) for style, text in lines]


def paint(lines):
    return [f"\033[{COLORS[style]}m{text}\033[0m" if style in COLORS else text for style, text in lines]


def render(data, discover=False, db=None, width=80, clients=None):
    """Plain text with every detail."""
    return "\n".join(text for _, text in layout(collect(data, discover, db, clients), width))


def draw(view, watch):
    size = shutil.get_terminal_size()
    tty = sys.stdout.isatty()
    live = watch and tty
    lines = layout(view, size.columns, size.lines - 1 if live else None, not watch,
                   time.strftime("%H:%M:%S") if watch else "")
    text = paint(lines) if tty and "NO_COLOR" not in os.environ else [t for _, t in lines]
    if live:
        # Overwrite in place, because clearing the whole screen makes each refresh flicker.
        # Clear each line before its text: after a full line, \033[K can erase the last column.
        print("\033[H" + "".join("\033[K" + line + "\n" for line in text) + "\033[J", end="", flush=True)
    else:
        print("\n".join(text), flush=True)
    return size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--watch", nargs="?", const=5, type=int, metavar="SECONDS")
    parser.add_argument("--stale", type=int, default=300)
    parser.add_argument("--discover", action="store_true", help="read-only scan for new eligible Tern panes")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.managed:
        marker = Path(args.db).parent / "dashboard.live"
        try:
            lease = marker.open("r")
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (FileNotFoundError, BlockingIOError):
            return
    if args.stale < 1 or (args.watch is not None and args.watch < 1):
        parser.error("intervals must be positive")
    board = str(Path(__file__).with_name("board.py"))
    sys.stdout.reconfigure(errors="replace")
    clients = {}
    try:
        while True:
            if not Path(args.db).is_file():
                parser.error("run database missing")
            data = json.loads(read(sys.executable, board, "--db", args.db, "status",
                                   "--stale", str(args.stale)))
            identify([a["name"] for a in data["agents"] if a["kind"] == "tern"], clients)
            view = collect(data, args.discover, args.db, clients)
            size = draw(view, args.watch)
            if not args.watch:
                break
            deadline = time.monotonic() + args.watch
            while time.monotonic() < deadline:
                if args.managed and not marker.exists():
                    return
                time.sleep(0.2)
                if sys.stdout.isatty() and shutil.get_terminal_size() != size:
                    size = draw(view, args.watch)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(clean(getattr(exc, "stderr", None) or exc))


if __name__ == "__main__":
    main()
