"""Read-only discovery of eligible Tern panes for a specific workspace."""
import json
import os
import re
import subprocess
from pathlib import Path


def _read(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=5).stdout


def _canonical(path):
    try:
        return Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, TypeError):
        return None


def _excluded(name, exclude):
    values = set(str(value) for value in (exclude or ()))
    values.add(os.getenv("TERN_PANE", ""))
    return name in values


def _client(fg):
    program = Path(str(fg.get("program") or fg.get("name") or "")).name.lower()
    argv = [str(x).lower() for x in (fg.get("argv") or [])]
    # ACP clients are explicit and stable.
    if "acp" in argv[1:3] or any(x.endswith("/acp") for x in argv):
        if program != "tern":
            return None
        for client in ("claude", "codex", "opencode", "gemini", "pi"):
            if any(x == "--typed=" + client for x in argv):
                return client
        return None
    # Native TUI process names are sufficiently distinctive; shell wrappers are not.
    if program in ("claude", "claude-code"):
        return "claude"
    if program in ("codex", "codex-tui"):
        return "codex"
    if program in ("opencode", "opencode-ai"):
        return "opencode"
    if program in ("gemini", "gemini-cli"):
        return "gemini"
    if program in ("pi", "pi-coding-agent"):
        return "pi"
    return None


def _activity(name):
    data = json.loads(_read("tern", "inspect", "--json"))
    return next((p for p in data["panes"] if str(p["pane"]) == name), {})


def _unwrap(fg):
    argv = fg.get("argv") or []
    if fg.get("name") != "bash" or len(argv) < 2 or not isinstance(fg.get("pid"), int):
        return fg
    if Path(argv[1]) != Path.home() / ".local/bin/cc-launch":
        return fg
    rows = _read("ps", "-ww", "-p", ",".join(
        _read("pgrep", "-P", str(fg["pid"])).split()), "-o", "pid=,ppid=,args=")
    for row in rows.splitlines():
        pid, parent, command = row.split(None, 2)
        if parent == str(fg["pid"]) and re.match(r"^(?:.*/)?tern acp --typed=claude(?: |$)", command):
            return dict(name="tern", pid=int(pid), cwd=fg["cwd"],
                        argv=["tern", "acp", "--typed=claude"])
    return fg


def _welcome(lines):
    # ACP surfaces omit the empty input box. Accept only known startup text.
    for i, line in enumerate(lines):
        if line.startswith("Esc stops a turn") and "/agent switches agents" in line:
            return all(x.startswith(("- ", "Codex could not update marketplace ", "fatal: early EOF"))
                       or not x.strip() for x in lines[i + 1:])
    return False


def _listing():
    data = json.loads(_read("tern", "ls", "--json"))
    names = []
    sessions = data.get("sessions", [])
    owner = os.getenv("TERN_PANE")
    if owner:
        sessions = [session for session in sessions
                    if any(str(block.get("id")) == owner for tab in session.get("tabs", [])
                           for block in tab.get("blocks", []))]
    for session in sessions:
        for tab in session.get("tabs", []):
            for block in tab.get("blocks", []):
                value = block.get("id")
                if isinstance(value, int) and value > 0:
                    names.append(str(value))
    return list(dict.fromkeys(names))


def inspect_pane(name, workspace, exclude=()):
    """Inspect one pane without sending input; None means structurally ineligible."""
    if not isinstance(name, str) or not name.isascii() or not name.isdecimal() or str(int(name)) != name:
        return None
    if _excluded(name, exclude):
        return None
    expected = _canonical(workspace)
    if expected is None:
        return None
    try:
        meta = json.loads(_read("tern", "process", name, "--json"))
        fg = _unwrap(meta.get("foreground") or {})
        if str(meta.get("pane")) != name:
            return None
        cwd = _canonical(fg.get("cwd"))
        client = _client(fg)
        if cwd != expected or client is None:
            return None
        pid = fg.get("pid", meta.get("pid"))
        if type(pid) is not int or pid <= 0:
            return None
        view = _read("tern", "capture", name, "--surfaces")
        lines = view.rstrip().splitlines()
        # Remove known status footer for ACP and TUI; never return captured text.
        if lines and re.fullmatch(r"(?:\d+h )?(?:\d+m )?\d+(?:\.\d+)?s(?: · .*|)", lines[-1]):
            lines.pop()
        if lines and lines[-1] == "·":
            lines.pop()
        last = lines[-1].strip() if lines else ""
        screen = "\n".join(lines)
        prompt = re.search(r'^[\s┃│]*Ask anything(?:…|\.\.\.)[^\n]*$', screen, re.M)
        opencode_blocked = re.search(
            r"permission|approve|allow|working|running|\bbusy\b|esc\s+interrupt|interrupt",
            screen, re.I)
        opencode_ready = client == "opencode" and prompt and not opencode_blocked
        generic_ready = client != "opencode" and last == "Ready"
        acp = fg.get("name") == "tern"
        if acp or client == "opencode":
            info = _activity(name)
            if (info.get("working") is not False or info.get("hibernated")
                    or info.get("exited") is not None or info.get("draft")
                    or info.get("pending_permission")):
                return dict(name=name, client=client, ready=False, pid=pid, reason="busy or unconfirmed")
            completed = (re.fullmatch(r"PLAN_END [a-f0-9]{20}", last)
                         or re.fullmatch(r"EVIDENCE [a-f0-9]{24} .+", last))
            if acp and info.get("quiet_ms", 0) >= 1500 and (_welcome(lines) or completed):
                generic_ready = True
        if opencode_ready or generic_ready:
            return dict(name=name, client=client, ready=True, pid=pid, reason="ready candidate")
        if re.search(r"approve|permission|allow this|trust this", last, re.I):
            reason = "permission prompt"
        elif re.search(r"draft|unsent", last, re.I):
            reason = "draft input"
        elif last:
            reason = "busy or unconfirmed"
        else:
            reason = "no visible prompt"
        return dict(name=name, client=client, ready=False, pid=pid, reason=reason)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
        return None


def scan(workspace, exclude=()):
    """Return pane records for recognized clients in the exact workspace."""
    try:
        names = _listing()
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return []
    results = []
    for name in names:
        item = inspect_pane(name, workspace, exclude)
        if item is not None:
            results.append(item)
    return results
