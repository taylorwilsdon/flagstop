"""Cross-platform tests for Linux (/proc, desktop terminals) and Windows (Win32, wincon, WezTerm, WT)."""
import ctypes
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from flagstop import git_info, launch, server, sessions, terminals, tool_history, tool_use, unfinished, wincon


def ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


class LinuxSupportTest(unittest.TestCase):
    def test_proc_discovery_matches_stdin_pts_and_filters_daemons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = root / "proc"
            codex_dir = root / "codex"
            agy_dir = root / "agy"
            sess_dir = codex_dir / "sessions" / "2026"
            sess_dir.mkdir(parents=True)
            (agy_dir / "presence").mkdir(parents=True)
            rollout = sess_dir / "rollout-11111111-2222-3333-4444-555555555555.jsonl"
            rollout.write_text("")
            lock = agy_dir / "presence" / "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.lock"
            lock.write_text("")
            work = root / "repo"
            work.mkdir()

            def add_proc(pid, comm, fd0, extra_fds=(), cmdline=()):
                p = proc / str(pid)
                (p / "fd").mkdir(parents=True)
                (p / "comm").write_text(comm + "\n")
                (p / "cmdline").write_bytes(b"\x00".join(a.encode() for a in cmdline))
                os.symlink(str(work), p / "cwd")
                os.symlink(fd0, p / "fd" / "0")
                for idx, target in enumerate(extra_fds, start=3):
                    os.symlink(target, p / "fd" / str(idx))

            add_proc(101, "2.1.70", "/dev/pts/3")
            add_proc(102, "codex", "/dev/null", extra_fds=(str(rollout), "/dev/pts/9"))
            add_proc(103, "agy", "/dev/pts/5", extra_fds=(str(lock),))
            add_proc(104, "node", "/dev/pts/6", cmdline=("node", "/usr/lib/@anthropic-ai/claude-code/cli.js"))
            add_proc(105, "python3", "/dev/pts/7", cmdline=("python3", "app.py"))

            uid = proc.stat().st_uid
            with patch.object(sessions, "CODEX", codex_dir), patch.object(sessions, "AGY", agy_dir):
                found = {p["pid"]: p for p in sessions.processes_linux(proc_root=proc, uid=uid)}

            self.assertEqual(set(found), {101, 102, 103, 104})
            self.assertEqual((found[101]["cmd"], found[101]["tty"]), ("2.1.70", "/dev/pts/3"))
            self.assertEqual(found[102]["tty"], "")
            self.assertIn("11111111-2222-3333-4444-555555555555", found[102]["logs"])
            self.assertEqual(found[103]["locks"], ["aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"])
            self.assertEqual((found[104]["cmd"], found[104]["tty"]), ("claude", "/dev/pts/6"))

    def test_linux_foreground_and_codex_start_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc / "stat").write_text("cpu 0 0\nbtime 1700000000\n")
            # Fields after ') ': state ppid pgrp session tty_nr tpgid ... [19]=starttime
            def make_stat(pid, comm, state, pgrp, tpgid, ticks):
                p = proc / str(pid)
                p.mkdir()
                fields = [state, "1", str(pgrp), str(pgrp), "34816", str(tpgid)] + ["0"] * 13 + [str(ticks), "0"]
                (p / "stat").write_text(f"{pid} ({comm}) " + " ".join(fields) + "\n")

            make_stat(200, "codex (tui)", "S", 200, 200, 5000)
            make_stat(201, "codex", "S", 201, 999, 5000)
            make_stat(202, "codex", "T", 202, 202, 5000)
            self.assertTrue(terminals.foreground_linux(200, proc_root=proc))
            self.assertFalse(terminals.foreground_linux(201, proc_root=proc))
            self.assertFalse(terminals.foreground_linux(202, proc_root=proc))

            with patch.object(os, "sysconf", return_value=100):
                starts = sessions._codex_starts_linux([200], proc_root=proc)
            self.assertEqual(starts, {200: 1700000050})

    def test_linux_scan_skips_jxa_and_matches_pts(self):
        with patch.object(terminals, "IS_MAC", False), \
                patch.object(terminals, "IS_LINUX", True), \
                patch.object(terminals, "IS_WIN", False), \
                patch("flagstop.terminals.jxa") as jxa, \
                patch("flagstop.terminals.tmux_scan", return_value={
                    "/dev/pts/2": {"pane": "tmux:%1", "screen": "ok", "terminal": "tmux", "inputMode": "raw"},
                }), \
                patch("flagstop.terminals.wezterm_scan", return_value={}), \
                patch("flagstop.terminals.kitty_scan", return_value={}):
            result = terminals.scan_all({"action": "scan", "ttys": ["/dev/pts/2", "/dev/pts/9"]})
        jxa.assert_not_called()
        self.assertIn("/dev/pts/2", result["terminals"])
        self.assertNotIn("error", result)

    def test_linux_available_includes_running_and_desktop_fallback(self):
        with patch.object(terminals, "IS_MAC", False), \
                patch.object(terminals, "IS_LINUX", True), \
                patch.object(terminals, "IS_WIN", False), \
                patch("flagstop.terminals.wezterm_bin", return_value=""), \
                patch("flagstop.terminals.kitty_bin", return_value=""), \
                patch("flagstop.terminals.tmux_has_server", return_value=True), \
                patch("flagstop.terminals.tmux_panes", return_value=[{"pane_id": "%1"}]), \
                patch("flagstop.terminals.linux_desktop_terminal",
                      return_value=("/usr/bin/alacritty", "Alacritty", lambda b, sh, c: [b, "-e", sh, "-lc", c])):
            targets = terminals.available()
        self.assertEqual([(t["id"], t["running"]) for t in targets], [("tmux", True), ("desktop", False)])


class WindowsSupportTest(unittest.TestCase):
    def test_wincon_struct_abi_sizes_and_input_decoding(self):
        self.assertEqual(ctypes.sizeof(wincon.KEY_EVENT_RECORD), 16)
        self.assertEqual(ctypes.sizeof(wincon.INPUT_RECORD), 20)

        vt_events = wincon.decode_input_events("hi 🐙\r\x03", vt_mode=True)
        # 'h','i',' ', high-surrogate, low-surrogate, '\r', '\x03'
        self.assertEqual(len(vt_events), 7)
        self.assertEqual(vt_events[5], (wincon.VK_RETURN, 0x0D, 0))
        self.assertEqual(vt_events[6], (0x43, 0x03, wincon.LEFT_CTRL_PRESSED))

        legacy = wincon.decode_input_events("\x1b[200~a\nb\x1b[201~\x1b[A\x1b[3~\x1b[Z\x7f", vt_mode=False)
        self.assertEqual(legacy, [
            (0, ord("a"), 0),
            (wincon.VK_RETURN, 0x0D, wincon.SHIFT_PRESSED),
            (0, ord("b"), 0),
            (wincon.VK_UP, 0, 0),
            (wincon.VK_DELETE, 0, 0),
            (wincon.VK_TAB, 0x09, wincon.SHIFT_PRESSED),
            (wincon.VK_BACK, 0x08, 0),
        ])

    def test_windows_process_discovery_assigns_terminal_ids_and_locks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude_dir, codex_dir, agy_dir = root / "claude", root / "codex", root / "agy"
            (claude_dir / "sessions").mkdir(parents=True)
            (agy_dir / "presence").mkdir(parents=True)
            (codex_dir / "thread-writer-locks").mkdir(parents=True)
            (agy_dir / "presence" / "11111111-2222-3333-4444-555555555555.lock").write_text('{"pid": 300}')

            snap = [
                (100, 1, "claude.exe"),
                (200, 1, "codex.exe"),
                (201, 1, "codex.exe"),
                (300, 1, "agy.exe"),
                (400, 1, "node.exe"),
                (500, 1, "explorer.exe"),
            ]
            pebs = {
                100: dict(cwd=r"C:\dev\app", cmdline="claude.exe", has_console=True, env={"WEZTERM_PANE": "4"}),
                200: dict(cwd=r"C:\dev\app", cmdline="codex.exe", has_console=True, env={"WT_SESSION": "abc-123"}),
                201: dict(cwd=r"C:\dev\app", cmdline="codex.exe app-server", has_console=False, env={}),
                300: dict(cwd=r"C:\dev\app", cmdline="agy.exe", has_console=True, env={}),
                400: dict(cwd=r"C:\dev\app", cmdline=r'node.exe "C:\npm\@anthropic-ai\claude-code\cli.js"',
                          has_console=True, env={}),
            }
            with patch.object(sessions, "CLAUDE", claude_dir), \
                    patch.object(sessions, "CODEX", codex_dir), \
                    patch.object(sessions, "AGY", agy_dir), \
                    patch.object(sessions, "_win_snapshot_processes", return_value=snap), \
                    patch.object(sessions, "_win_peb_info", side_effect=lambda pid: pebs.get(pid)):
                found = {p["pid"]: p for p in sessions.processes_windows()}

            self.assertEqual(set(found), {100, 200, 201, 300, 400})
            self.assertEqual(found[100]["tty"], "wezterm:4")
            self.assertEqual(found[200]["tty"], "wt:200")
            self.assertEqual(found[201]["tty"], "")
            self.assertEqual(found[300]["tty"], "wincon:300")
            self.assertEqual(found[300]["locks"], ["11111111-2222-3333-4444-555555555555"])
            self.assertEqual((found[400]["cmd"], found[400]["tty"]), ("claude", "wincon:400"))

    def test_windows_scan_routing_and_launch(self):
        wez_panes = [{"pane_id": 4, "tty_name": None, "size": {"cols": 100, "rows": 30}}]

        def fake_wez(sock, args, input_text=None, timeout=4):
            if args[:1] == ["list"]:
                return ok(json.dumps(wez_panes))
            if args[:1] == ["get-text"]:
                return ok("❯ ready\n")
            if args[:1] == ["spawn"]:
                return ok("9\n")
            return ok()

        with patch.object(terminals, "IS_MAC", False), \
                patch.object(terminals, "IS_LINUX", False), \
                patch.object(terminals, "IS_WIN", True), \
                patch("flagstop.terminals.wezterm_bin", return_value=r"C:\Program Files\WezTerm\wezterm.exe"), \
                patch("flagstop.terminals.wezterm_sockets", return_value={"gui-sock-1": r"C:\sock"}), \
                patch("flagstop.terminals.wezterm_run", side_effect=fake_wez) as wez_run, \
                patch("flagstop.terminals.wincon_run", return_value={
                    "terminals": {"wt:200": {"pane": "wincon:200", "screen": "> hi",
                                             "terminal": "Windows Terminal", "inputMode": "raw"}}
                }) as wincon_run:
            scanned = terminals.scan_all({"action": "scan", "ttys": ["wezterm:4", "wt:200"]})
            self.assertEqual(scanned["terminals"]["wezterm:4"]["pane"], "wezterm:gui-sock-1:4")
            self.assertEqual(scanned["terminals"]["wt:200"]["pane"], "wincon:200")

            # Malformed or mismatched wincon pane IDs are rejected before spawning wincon.py.
            wincon_run.reset_mock()
            bad = terminals.dispatch(action="read", pane="wincon:999", tty="wt:200")
            self.assertIn("error", bad)
            wincon_run.assert_not_called()

            # WezTerm launch on Windows uses --cwd and returns synthetic wezterm:<id> tty.
            launched = terminals.dispatch(action="launch", terminal="wezterm", command="claude",
                                          cwd=r"C:\dev\app", argv=["claude", "--model", "opus"])
            self.assertEqual(launched, {"tty": "wezterm:9", "terminal": "WezTerm"})
            self.assertEqual(wez_run.call_args_list[-2].args[1], ["spawn", "--cwd", r"C:\dev\app"])

    def test_windows_available_and_wt_launch(self):
        with patch.object(terminals, "IS_MAC", False), \
                patch.object(terminals, "IS_LINUX", False), \
                patch.object(terminals, "IS_WIN", True), \
                patch("flagstop.terminals.wezterm_bin", return_value=""), \
                patch("flagstop.terminals.wt_bin", return_value=r"C:\WindowsApps\wt.exe"), \
                patch("flagstop.terminals._win_shell", return_value=r"C:\Windows\pwsh.exe"), \
                patch("flagstop.terminals.subprocess.Popen") as popen:
            targets = terminals.available()
            self.assertEqual([t["id"] for t in targets], ["wt", "console"])
            res = terminals.dispatch(action="launch", terminal="wt", command="",
                                     cwd=r"C:\dev\my app", argv=["claude", "--model", "sonnet"])
            self.assertEqual(res, {"tty": "", "terminal": "Windows Terminal"})
            cmd = popen.call_args.args[0]
            self.assertEqual(cmd[:6], [r"C:\WindowsApps\wt.exe", "-w", "0", "new-tab", "-d", r"C:\dev\my app"])

    def test_windows_terminate_graceful_then_force(self):
        calls = []
        alive = iter([True, False])
        with patch.object(server.os, "name", "nt"), \
                patch("flagstop.server.subprocess.run", side_effect=lambda cmd, **kw: calls.append(cmd)), \
                patch("flagstop.server.terminals.process_alive", side_effect=lambda _: next(alive, False)), \
                patch("flagstop.server.time.sleep"):
            server.terminate(1234, grace=0.5)
        self.assertEqual(calls, [["taskkill", "/PID", "1234", "/T"]])

        calls.clear()
        with patch.object(server.os, "name", "nt"), \
                patch("flagstop.server.subprocess.run", side_effect=lambda cmd, **kw: calls.append(cmd)), \
                patch("flagstop.server.terminals.process_alive", return_value=True), \
                patch("flagstop.server.time.sleep"):
            server.terminate(1234, grace=0)
        self.assertEqual(calls, [["taskkill", "/PID", "1234", "/T"], ["taskkill", "/PID", "1234", "/T", "/F"]])

    def test_windows_paths_and_tool_parsing(self):
        win_home = PureWindowsPath(r"C:\Users\Alice")
        with patch.object(git_info.os, "name", "nt"), \
                patch.object(git_info.Path, "home", return_value=win_home):
            self.assertEqual(git_info.shorten(r"c:\users\alice\repo"), "~/repo")
            self.assertEqual(git_info.shorten("C:/Users/Alice/repo"), "~/repo")
            self.assertEqual(git_info.shorten(r"D:\other"), r"D:\other")

        with patch.object(unfinished.os, "name", "nt"):
            self.assertTrue(unfinished.inside(r"C:\Repo\Sub", "c:/repo"))
            self.assertFalse(unfinished.inside(r"C:\Repo2", r"C:\Repo"))

        tools = tool_use.ToolUse()
        self.assertEqual(tools.skill(None, r"C:\Users\dev\.claude\skills\demo\SKILL.md"), "demo")
        self.assertEqual(tool_history.filename(r"C:\dev\src\main.py"), "main.py")
        self.assertEqual(tool_history.command_label(["pwsh.exe", "-Command", "git.exe status"]), "git status")

        with patch.object(launch.os, "name", "nt"), \
                patch("flagstop.launch.choices", return_value={"models": [], "efforts": []}), \
                tempfile.TemporaryDirectory() as tmp:
            cmd = launch.command("claude", tmp)
            self.assertIn("Set-Location -LiteralPath", cmd)
            self.assertIn("& 'claude'", cmd)


if __name__ == "__main__":
    unittest.main()
