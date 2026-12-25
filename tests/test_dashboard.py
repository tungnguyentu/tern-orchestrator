import fcntl
import json
import os
from pathlib import Path
import pty
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "tern-orchestrator" / "scripts"))
import dashboard

SCRIPTS = Path(dashboard.__file__).parent


def task(id, state="queued", agent=None, deps=(), scope=(".",), **extra):
    return dict(dict(id=id, role="worker", state=state, stale=False, age=5, agent=agent, deps=list(deps),
                     scope=list(scope), token="private", evidence="", brief="Do " + id), **extra)


def sample():
    agents = [dict(name=n, kind=k, role=r, state=s) for n, k, r, s in (
        ("700000000011", "tern", "worker", "busy"), ("700000000021", "tern", "planner", "idle"),
        ("700000000031", "tern", "worker", "idle"), ("700000000041", "tern", "worker", "idle"),
        ("auto-codex-verifier-1", "codex", "verifier", "idle"), ("ui", "native", "worker", "busy"))]
    tasks = [task("A", "done", "700000000031", scope=["src/api"], evidence="12 tests pass"),
             task("B", "running", "700000000011", ["A"], ["packages/web-client/components/navigation",
                  "packages/web-client/README.md", "docs"], brief="Sửa thanh điều hướng"),
             task("C", "failed", "700000000031", evidence=unicodedata.normalize(
                  "NFD", "Lỗi cấu hình ở dịch vụ/hàng đợi/kiểm tra ") + "漢字" * 40),
             task("D", "running", "ui", scope=["src/ui"], stale=True, age=4000),
             task("E", deps=["A"], scope=["src/api"]), task("F", deps=["A", "B"], role="verifier"),
             task("G", scope=["SRC/ui/menu"])]
    clients = {"700000000011": "opencode", "700000000021": "codex", "700000000031": "claude",
               "700000000041": None}
    return dict(workspace="/work/a-long-parent-folder/shop", paused=False, agents=agents, tasks=tasks), clients


def row(lines, text):
    return next(line for line in lines if text in line)


class DashboardTests(unittest.TestCase):
    @patch.dict(os.environ, TERN_PANE="12")
    @patch("discovery._activity", new=lambda name: {"working": False})
    @patch("discovery._read")
    def test_discovery(self, read):
        self.assertEqual(dashboard.probe("12", "/"), "self")
        self.assertEqual(dashboard.probe("@focused", "/"), "invalid pane")
        read.assert_not_called()
        meta = {"pane": 13, "foreground": {"name": "tern", "pid": 123, "cwd": "/",
                "argv": ["tern", "acp", "--typed=claude"]}}
        read.side_effect = [json.dumps(meta), "Ready\n", json.dumps(meta),
                            "Ready\nApprove?", '{"pane":13,"foreground":{"name":"sh"}}']
        self.assertIn("candidate", dashboard.probe("13", "/"))
        self.assertNotIn("candidate", dashboard.probe("13", "/"))
        self.assertNotIn("candidate", dashboard.probe("13", "/"))
        self.assertTrue(all(c.args[1] in {"capture", "process"} for c in read.call_args_list))

    @patch.dict(os.environ, TERN_PANE="12")
    @patch("discovery._activity", new=lambda name: {"working": False})
    @patch("discovery._read")
    def test_ready_with_metadata(self, read):
        meta = json.dumps({"pane": 13, "foreground": {"name": "tern", "pid": 123, "cwd": "/",
                           "argv": ["tern", "acp", "--typed=codex"]}})
        timing = "45s · 355K tok · $1.08 this turn · 39.3 tok/s · 03:52 PM"
        read.side_effect = [meta, "Ready\n·\n" + timing, meta, "Ready\nApprove?\n" + timing]
        self.assertIn("candidate", dashboard.probe("13", "/"))
        self.assertNotIn("candidate", dashboard.probe("13", "/"))

    def test_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "db")
            token = "a" * 32
            path = Path(db + ".attempts") / (token + ".json")
            path.parent.mkdir()
            self.assertIsNone(dashboard.diagnostic(db, token))
            path.write_text(json.dumps(dict(token="wrong", pid=12)))
            self.assertIsNone(dashboard.diagnostic(db, token))
            path.write_text(json.dumps(dict(token=token, pid=12, started="Tue Dec 22")))
            self.assertEqual(dashboard.diagnostic(db, token), "PID 12  START Tue Dec 22")

    @patch("dashboard.probe")
    def test_display(self, probe):
        data = {"workspace": "/", "paused": True,
                "agents": [dict(name="1", kind="tern", role="worker", state="busy")],
                "tasks": [dict(id="X", role="worker", state="running", stale=True, age=333,
                               agent="1", deps=["A"], scope=["src"], token="private",
                               evidence="check\x1b[2J")]}
        result = dashboard.render(data, True)
        probe.assert_not_called()
        for key in ("PAUSED", "STALE", "5m 33s", "src", "check"):
            self.assertIn(key, result)
        self.assertNotIn("private", result)
        self.assertNotIn("\x1b", result)

    def test_agents_have_readable_names_and_current_task(self):
        data, clients = sample()
        lines = dashboard.render(data, width=100, clients=clients).splitlines()
        agents = lines[lines.index("AGENTS"):lines.index("TASKS")]
        for label in ("Codex #0021", "Claude Code #0031", "Pane #0041", "Codex verifier-1"):
            self.assertIn("idle", row(agents, label))
        self.assertIn("B  Sửa thanh điều hướng", row(agents, "OpenCode #0011"))
        self.assertIn("700000000011", "\n".join(agents))

    def test_clipped_id_and_dependencies_stay_available(self):
        name, deps = "checkout-" * 5, [f"dependency-{i}" for i in range(9)]
        data = dict(sample()[0], tasks=[task(d, "done") for d in deps] + [task(name, deps=deps)])
        for full in (True, False):
            text = "\n".join(x for _, x in dashboard.layout(dashboard.collect(data), 79, full=full))
            self.assertIn(name, text)
            self.assertIn("dependency-8✓", text)

    def test_labels_stay_unique(self):
        data, _ = sample()
        data["agents"] = [dict(name=n, kind=k, role="worker", state="idle") for n, k in (
            ("710000", "tern"), ("720000", "tern"), ("auto-codex-x", "codex"), ("x", "codex"))]
        lines = dashboard.render(data, width=100).splitlines()
        rows = lines[lines.index("AGENTS") + 2:][:4]
        self.assertEqual(len({line.split("worker")[0] for line in rows}), 4)

    def test_tasks_show_what_they_wait_for(self):
        data, clients = sample()
        lines = dashboard.render(data, width=79, clients=clients).splitlines()
        self.assertIn("1/7 done", "\n".join(lines))
        self.assertIn("✗ 1 failed   ! 1 STALE   ● 1 running   ▸ 1 ready   ○ 2 waiting", lines)
        self.assertRegex(row(lines, "○ F"), r"waiting .* B scope:D A✓$")
        self.assertRegex(row(lines, "○ G"), r"waiting .* scope:D$")
        self.assertRegex(row(lines, "▸ E"), r"ready .* A✓$")
        self.assertIn("1h 06m", row(lines, "! D"))

    def test_columns_line_up(self):
        data, clients = sample()
        lines = dashboard.render(data, width=79, clients=clients).splitlines()
        lines = lines[lines.index("TASKS"):]
        header, body = lines[1], [x for x in lines if x[:2] in ("✓ ", "● ", "✗ ", "! ", "▸ ", "○ ")]
        self.assertEqual(len(body), 7)
        for name in ("STATE", "ROLE", "AGENT", "UPDATED", "DEPENDS ON"):
            at = header.index(name)
            for line in body:
                self.assertEqual(line[at - 1], " ")
                self.assertNotEqual(line[at], " ")

    def test_fits_every_width(self):
        data, clients = sample()
        found = [dict(name="700000000051", client="gemini", ready=True, pid=9, reason="ready candidate")]
        with patch("discovery.scan", return_value=found), patch("dashboard.probe", return_value="hint"):
            view = dashboard.collect(data, True, None, clients)
        empty = dashboard.collect(dict(data, agents=[], tasks=[]))
        for width in (20, 40, 60, 63, 64, 79, 100, 161):
            for full in (True, False):
                lines = [text for v in (view, empty) for _, text in dashboard.layout(v, width, full=full)]
                self.assertLessEqual(max(map(dashboard.text_width, lines)), width)
        text = dashboard.render(dict(data, agents=[], tasks=[]))
        self.assertIn("Waiting for the first task", text)

    def test_paths_break_only_at_slashes(self):
        data, clients = sample()
        text = dashboard.render(data, width=40, clients=clients)
        names = "packages/web-client/components/navigation, packages/web-client/README.md, docs"
        scope = text[text.index("scope", text.index("● B")) + 5:].split("\n! ")[0].split("\n✗ ")[0]
        self.assertEqual("".join(scope.split()), names.replace(" ", ""))
        for part in ("packages/", "web-client/", "components/", "navigation", "README.md"):
            self.assertIn(part, scope)
        view = dashboard.collect(data, clients=clients)
        short = [text for _, text in dashboard.layout(view, 60, full=False)]
        self.assertIn("    scope   …/web-client/components/navigation +2 more", "\n".join(short))

    def test_short_pane_folds_finished_work_first(self):
        data, clients = sample()
        data["tasks"] = [task(f"old{i}", "done", evidence="ok") for i in range(30)] + data["tasks"]
        view = dashboard.collect(data, clients=clients)
        for rows in (40, 24, 18, 8):
            lines = [text for _, text in dashboard.layout(view, 79, rows, False)]
            self.assertLessEqual(len(lines), rows)
        lines = [text for _, text in dashboard.layout(view, 79, 22, False)]
        self.assertIn("31 done", row(lines, "✓ 31"))
        self.assertIn("waiting", row(lines, "○ F"))

    def test_planner_with_open_request(self):
        data, clients = sample()
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "db")
            Path(db + ".planning").write_text(json.dumps(dict(name="700000000021")))
            lines = dashboard.render(data, db=db, clients=clients).splitlines()
        self.assertIn("planning", row(lines, "Codex #0021"))

    @patch("dashboard.read")
    def test_identify_keeps_last_name_when_lookup_fails(self, read):
        read.return_value = json.dumps(dict(foreground=dict(name="opencode", argv=["opencode"])))
        known = dashboard.identify(["5"], {})
        self.assertEqual(known, {"5": "opencode"})
        read.side_effect = OSError
        self.assertEqual(dashboard.identify(["5", "6"], known), {"5": "opencode", "6": None})
        read.side_effect = None
        read.return_value = json.dumps(dict(foreground=dict(name="zsh", argv=["zsh"])))
        self.assertEqual(dashboard.identify(["5"], known)["5"], None)

    def test_piped_output_is_plain_and_terminal_follows_resize(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "board.sqlite")
            board = [sys.executable, "-B", SCRIPTS / "board.py", "--db", db]
            subprocess.run([*board, "init", "--workspace", tmp], check=True, stdout=subprocess.DEVNULL)
            subprocess.run([*board, "add", "T1", "--brief", "first"], check=True, stdout=subprocess.DEVNULL)
            command = [sys.executable, "-B", SCRIPTS / "dashboard.py", "--db", db]
            plain = subprocess.check_output(command, text=True)
            self.assertNotIn("\x1b", plain)
            self.assertTrue(plain.startswith("ACTIVE"))
            try:
                master, slave = pty.openpty()
            except OSError as exc:
                self.skipTest(f"no pseudo-terminal here: {exc}")
            self.addCleanup(os.close, master)

            def resize(columns):
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, columns, 0, 0))

            def until(text):
                output, deadline = b"", time.monotonic() + 10
                while text.encode() not in output and time.monotonic() < deadline:
                    if select.select([master], [], [], 0.2)[0]:
                        output += os.read(master, 65536)
                self.assertIn(text, output.decode(errors="replace"))

            resize(79)
            view = subprocess.Popen([*command, "--watch", "600"], stdout=slave, stderr=slave)
            try:
                until("ROLE    AGENT")
                resize(50)
                until("STATE  UPDATED")
            finally:
                view.terminate()
                view.wait(timeout=5)
                os.close(slave)
