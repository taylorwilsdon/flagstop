import json
import subprocess
import unittest
from unittest.mock import patch

from flagstop import terminals


def ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


class TerminalsTest(unittest.TestCase):
    def test_scan_merges_backends_and_suppresses_jxa_error_when_all_matched(self):
        with patch("flagstop.terminals.jxa", return_value={
            "terminals": {"/dev/ttys001": {"pane": "terminal:1:/dev/ttys001", "screen": "hi",
                                           "terminal": "Terminal", "inputMode": "line"}},
            "error": "Cannot reach iTerm2.",
        }), patch("flagstop.terminals.tmux_scan", return_value={
            "/dev/ttys002": {"pane": "tmux:%3", "screen": "ok", "terminal": "tmux", "inputMode": "raw"},
        }) as tmux_scan, patch("flagstop.terminals.wezterm_scan") as wez_scan, \
                patch("flagstop.terminals.kitty_scan") as kitty_scan:
            result = terminals.scan_all({"action": "scan", "ttys": ["/dev/ttys001", "/dev/ttys002"]})
        self.assertEqual(set(result["terminals"]), {"/dev/ttys001", "/dev/ttys002"})
        self.assertNotIn("error", result)
        tmux_scan.assert_called_once_with(["/dev/ttys002"])
        wez_scan.assert_not_called()
        kitty_scan.assert_not_called()

    def test_scan_surfaces_jxa_error_when_ttys_remain_unmatched(self):
        with patch("flagstop.terminals.jxa", return_value={"terminals": {}, "error": "Automation denied."}), \
                patch("flagstop.terminals.tmux_scan", return_value={}), \
                patch("flagstop.terminals.wezterm_scan", return_value={}), \
                patch("flagstop.terminals.kitty_scan", return_value={}):
            result = terminals.scan_all({"action": "scan", "ttys": ["/dev/ttys009"]})
        self.assertEqual(result["error"], "Automation denied.")

    def test_tmux_scan_read_reply_and_launch(self):
        pane_row = "/dev/ttys005\t%7\t120\t40\t@1\t$0\n"
        sent_cmds = []

        def fake_tmux(args, timeout=4):
            sent_cmds.append(args)
            if args[0] == "list-panes":
                return ok(pane_row)
            if args[0] == "capture-pane":
                return ok("❯ ready\n")
            if args[0] == "send-keys":
                return ok()
            if args[0] == "new-window":
                return ok("%8\t/dev/ttys006\n")
            if args[0] in ("select-window", "select-pane", "kill-pane", "list-clients"):
                return ok()
            return ok()

        with patch("flagstop.terminals.tmux_has_server", return_value=True), \
                patch("flagstop.terminals.tmux_run", side_effect=fake_tmux), \
                patch("flagstop.terminals.foreground", return_value=True), \
                patch("flagstop.terminals.time.sleep"):
            scanned = terminals.tmux_scan(["/dev/ttys005"])
            self.assertEqual(scanned["/dev/ttys005"]["pane"], "tmux:%7")
            self.assertEqual((scanned["/dev/ttys005"]["cols"], scanned["/dev/ttys005"]["rows"]), (120, 40))

            res = terminals.dispatch(action="reply", pane="tmux:%7", tty="/dev/ttys005",
                                     pid=42, text="hi", screen="❯ ready")
            self.assertEqual(res, {"ok": True})
            hex_calls = [c for c in sent_cmds if c[0] == "send-keys"]
            self.assertEqual(len(hex_calls), 2)
            self.assertEqual(hex_calls[0][:4], ["send-keys", "-t", "%7", "-H"])
            self.assertEqual(hex_calls[1], ["send-keys", "-t", "%7", "-H", "0d"])

            launched = terminals.dispatch(action="launch", terminal="tmux", command="cd -- /tmp && claude")
            self.assertEqual(launched, {"tty": "/dev/ttys006", "terminal": "tmux"})

            # Malformed pane IDs are rejected before calling tmux.
            bad = terminals.dispatch(action="read", pane="tmux:%7;rm", tty="/dev/ttys005")
            self.assertIn("error", bad)

    def test_wezterm_scan_action_and_socket_allowlist(self):
        panes = [{"pane_id": 3, "tty_name": "/dev/ttys012", "size": {"cols": 110, "rows": 32}}]
        writes = []

        def fake_wez(sock, args, input_text=None, timeout=4):
            if args[:1] == ["list"]:
                return ok(json.dumps(panes))
            if args[:1] == ["get-text"]:
                return ok("> prompt\n")
            if args[:1] == ["send-text"]:
                writes.append((sock, args, input_text))
                return ok()
            if args[:1] == ["spawn"]:
                return ok("3\n")
            return ok()

        with patch("flagstop.terminals.wezterm_bin", return_value="/usr/local/bin/wezterm"), \
                patch("flagstop.terminals.wezterm_sockets", return_value={"gui-sock-99": "/tmp/gui-sock-99"}), \
                patch("flagstop.terminals.wezterm_run", side_effect=fake_wez), \
                patch("flagstop.terminals.foreground", return_value=True), \
                patch("flagstop.terminals.time.sleep"):
            scanned = terminals.wezterm_scan(["/dev/ttys012"])
            pane_id = scanned["/dev/ttys012"]["pane"]
            self.assertEqual(pane_id, "wezterm:gui-sock-99:3")

            res = terminals.dispatch(action="type", pane=pane_id, tty="/dev/ttys012",
                                     pid=7, text="y", screen="> prompt")
            self.assertTrue(res["ok"])
            self.assertEqual(writes[0][1], ["send-text", "--pane-id", "3", "--no-paste"])
            self.assertEqual(writes[0][2], "y")

            # Unknown socket keys from untrusted pane IDs are rejected.
            bad = terminals.dispatch(action="read", pane="wezterm:../evil:3", tty="/dev/ttys012")
            self.assertIn("error", bad)

            launched = terminals.dispatch(action="launch", terminal="wezterm", command="cd -- /tmp && codex")
            self.assertEqual(launched, {"tty": "/dev/ttys012", "terminal": "WezTerm"})

    def test_kitty_scan_theme_and_action(self):
        ls_data = [{"tabs": [{"windows": [{"id": 5, "pid": 500, "columns": 100, "lines": 30,
                                           "foreground_processes": [{"pid": 501}]}]}]}]
        colors = "background #002b36\nforeground #839496\ncolor6 #2aa198\n"
        writes = []

        def fake_kitty(sock, args, input_text=None, timeout=4):
            if args == ["ls"]:
                return ok(json.dumps(ls_data))
            if args[:1] == ["get-text"]:
                return ok("❯ ask\n")
            if args[:1] == ["get-colors"]:
                return ok(colors)
            if args[:1] == ["send-text"]:
                writes.append((sock, args, input_text))
                return ok()
            if args[:1] == ["launch"]:
                return ok("5\n")
            return ok()

        with patch("flagstop.terminals.kitty_bin", return_value="/opt/homebrew/bin/kitten"), \
                patch("flagstop.terminals.kitty_sockets", return_value={"abc123": "unix:/tmp/kitty-1"}), \
                patch("flagstop.terminals.kitty_run", side_effect=fake_kitty), \
                patch("flagstop.terminals.pids_to_ttys", return_value={500: "/dev/ttys020"}), \
                patch("flagstop.terminals.foreground", return_value=True), \
                patch("flagstop.terminals.time.sleep"):
            scanned = terminals.kitty_scan(["/dev/ttys020"])
            info = scanned["/dev/ttys020"]
            self.assertEqual(info["pane"], "kitty:abc123:5")
            self.assertEqual(info["theme"], {"bg": "#002b36", "fg": "#839496", "accent": "#2aa198"})

            res = terminals.dispatch(action="paste", pane=info["pane"], tty="/dev/ttys020",
                                     pid=501, text="hello", screen="❯ ask")
            self.assertTrue(res["ok"])
            self.assertEqual(writes[0][2], "\x1b[200~hello\x1b[201~")

            launched = terminals.dispatch(action="launch", terminal="kitty", command="cd -- /tmp && agy")
            self.assertEqual(launched, {"tty": "/dev/ttys020", "terminal": "Kitty"})

    def test_available_prefers_running_terminal_over_closed_iterm(self):
        with patch("flagstop.terminals.jxa", return_value={"iterm": False, "terminal": True}), \
                patch("flagstop.terminals.app_exists", return_value=True), \
                patch("flagstop.terminals.wezterm_bin", return_value=""), \
                patch("flagstop.terminals.kitty_bin", return_value=""), \
                patch("flagstop.terminals.tmux_has_server", return_value=False):
            found = terminals.available()
            default = terminals.default_launch_backend()
        self.assertEqual([t["id"] for t in found], ["terminal", "iterm"])
        self.assertEqual(default, "terminal")

    def test_dispatch_routes_terminal_and_legacy_iterm_panes(self):
        with patch("flagstop.terminals.jxa", return_value={"ok": True}) as jxa:
            terminals.dispatch(action="focus", pane="terminal:1:/dev/ttys001", tty="/dev/ttys001")
            self.assertEqual(jxa.call_args.args[0]["backend"], "terminal")
            terminals.dispatch(action="focus", pane="legacy-uuid", tty="/dev/ttys002")
            self.assertEqual(jxa.call_args.args[0]["backend"], "iterm")


if __name__ == "__main__":
    unittest.main()
