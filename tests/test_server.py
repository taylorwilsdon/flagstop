import json
import signal
import socket
import subprocess
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flagstop.history import History
from flagstop.server import Flagstop, Handler, terminate
from flagstop.sessions import parse_processes


class SmokeTest(unittest.TestCase):
    def test_only_stdin_owns_the_terminal(self):
        daemon, tui = parse_processes("""p123
ccodex
f0
n/dev/null
f18
n/dev/ttys001
p456
ccodex
f0
n/dev/ttys002""".splitlines())
        self.assertFalse(daemon["tty"])
        self.assertEqual(tui["tty"], "/dev/ttys002")

    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_revalidate_inputs(self, discover, bridge):
        session = dict(id="agy-42", tty="/dev/ttys002", pid=42, messages=[], updated=0,
                       cwd="/tmp", status="idle")
        discover.side_effect = lambda: [session.copy()]
        pane = dict(screen="Do you want to proceed?", pane="abc")
        bridge.return_value = {"terminals": {session["tty"]: pane}}
        app = Flagstop()
        s = app.view("")["detail"]
        self.assertEqual(s["status"], "waiting")
        with self.assertRaises(ValueError):
            app.act(dict(s, action="reply", text="hello"))
        pane["screen"] = "Other prompt"
        with self.assertRaises(ValueError):
            app.act(dict(s, action="enter"))
        app.act(dict(s, action="reply", text="line 1\nline 2"))
        self.assertEqual(bridge.call_args.kwargs["pid"], 42)
        pane["pane"] = "xyz"
        with self.assertRaises(ValueError):
            app.act(dict(s, action="reply", text="hello"))
        self.assertEqual(bridge.call_args.kwargs["action"], "scan")
        discover.side_effect = lambda: []
        with self.assertRaises(ValueError):
            app.act(dict(s, action="enter"))

    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_terminal_input(self, discover, bridge):
        session = dict(id="agy-42", tty="/dev/ttys002", pid=42, messages=[], updated=0,
                       cwd="/tmp", status="idle")
        discover.side_effect = lambda: [session.copy()]
        pane = dict(screen=">", pane="abc")
        writes = []

        def send(**request):
            if request["action"] == "scan":
                return {"terminals": {session["tty"]: pane}}
            self.assertEqual(request["screen"], pane["screen"])
            writes.append((request["action"], request["text"]))
            pane["screen"] += request["text"]
            return {"ok": True, "screen": pane["screen"], "cols": 90, "rows": 30}

        bridge.side_effect = send
        app = Flagstop()
        s = app.view("")["detail"]
        echo = app.act(dict(s, action="type", text=" "))
        self.assertEqual((app.sessions[0]["cols"], app.sessions[0]["rows"]), (90, 30))
        with self.assertRaises(ValueError):
            app.act(dict(s, action="enter"))
        for key, text in [("type", "hi 🐙"), ("left", ""), ("backspace", ""), ("ctrl-c", ""),
                          ("paste", "a\nb"), ("enter", "")]:
            echo = app.act(dict(s, action=key, text=text, revision=echo["revision"]))
        self.assertEqual(writes, [("type", " "), ("type", "hi 🐙"), ("type", "\x1b[D"),
                                  ("type", "\x7f"), ("type", "\x03"), ("paste", "a\nb"),
                                  ("type", "\r")])

    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_terminal_guards(self, discover, bridge):
        app = Flagstop()
        for action, text in [("type", ""), ("type", "a\nb"), ("type", "\r"), ("type", "\x03"),
                             ("paste", "\x1b[201~"), ("paste", "a" * 12001), ("ctrl-abc", "")]:
            with self.subTest(action=action), self.assertRaises(ValueError):
                app.act(dict(action=action, text=text))
        discover.assert_not_called()
        session = dict(id="claude-1", tty="/dev/ttys001", pid=1, messages=[], updated=0,
                       cwd="/tmp", status="idle")
        discover.side_effect = lambda: [session.copy()]
        pane = dict(screen="Enter to confirm", pane="abc")
        bridge.return_value = {"terminals": {session["tty"]: pane}}
        s = app.view("")["detail"]
        for changes in [dict(tty="other"), dict(pane="other"), dict(revision="old")]:
            with self.assertRaises(ValueError):
                app.act(dict(s, action="type", text="y", **changes))
        session["status"] = "shell"
        with self.assertRaises(ValueError):
            app.act(dict(s, action="paste", text="hi"))
        self.assertTrue(all(c.kwargs["action"] == "scan" for c in bridge.call_args_list))

    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_terminal_fast_poll_and_theme_cache(self, discover, bridge):
        session = dict(id="claude-7", tty="/dev/ttys003", pid=7, messages=[], updated=0,
                       cwd="/tmp", status="idle")
        discover.side_effect = lambda: [session.copy()]
        pane = dict(
            screen="line 1\nline 2",
            pane="pane-7",
            cols=120,
            rows=40,
            processing=False,
            theme={"bg": "#002B36", "fg": "#839496", "accent": "#2aa198", "bad": "red;url(x)"},
        )

        def send(**request):
            if request["action"] == "scan":
                info = dict(pane)
                if "pane-7" in request.get("cachedThemes", []):
                    info.pop("theme", None)
                return {"terminals": {session["tty"]: info}}
            if request["action"] == "read":
                return dict(pane)
            pane["screen"] += request["text"]
            return {"ok": True, "screen": pane["screen"]}

        bridge.side_effect = send
        app = Flagstop()
        view = app.view("")
        s = view["detail"]
        self.assertEqual(s["theme"], {"bg": "#002b36", "fg": "#839496", "accent": "#2aa198"})
        self.assertNotIn("theme", view["sessions"][0])
        self.assertEqual((s["cols"], s["rows"]), (120, 40))

        # Unchanged poll skips screen payload and reuses cached theme.
        same = app.terminal(s["id"], s["pane"], s["tty"], s["revision"])
        self.assertTrue(same["unchanged"])
        self.assertNotIn("screen", same)
        self.assertEqual(bridge.call_args.kwargs["action"], "read")
        self.assertFalse(bridge.call_args.kwargs["needTheme"])

        # Changed poll returns fresh screen and detects prompts.
        pane["screen"] = "Do you want to proceed?"
        pane["processing"] = True
        updated = app.terminal(s["id"], s["pane"], s["tty"], s["revision"])
        self.assertFalse(updated["unchanged"])
        self.assertEqual(updated["screen"], "Do you want to proceed?")
        self.assertTrue(updated["prompt"])
        self.assertTrue(updated["processing"])

        # A stale read that raced with act() must not overwrite act()'s cached screen.
        def race_read(**request):
            if request["action"] == "read":
                app.action_seq += 1
                return dict(pane, screen="stale frame")
            return send(**request)
        bridge.side_effect = race_read
        app.terminal(s["id"], s["pane"], s["tty"], "")
        self.assertEqual(app.sessions[0]["screen"], "Do you want to proceed?")

        # Mismatched or closed pane signals stale so the UI triggers full discovery.
        bridge.side_effect = send
        self.assertTrue(app.terminal(s["id"], "other-pane", s["tty"], "")["stale"])
        bridge.side_effect = lambda **_: {"error": "This iTerm2 pane has closed."}
        self.assertTrue(app.terminal(s["id"], s["pane"], s["tty"], "")["stale"])

    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_terminal_keys_batch_and_prompt_guard(self, discover, bridge):
        session = dict(id="agy-9", tty="/dev/ttys009", pid=9, messages=[], updated=0,
                       cwd="/tmp", status="idle")
        discover.side_effect = lambda: [session.copy()]
        pane = dict(screen="❯ ", pane="pane-9")
        sent = []

        def send(**request):
            if request["action"] == "scan":
                return {"terminals": {session["tty"]: dict(pane)}}
            sent.append(request)
            for step in request["steps"]:
                pane["screen"] += step["text"]
            return {"ok": True, "screen": pane["screen"]}

        bridge.side_effect = send
        app = Flagstop()
        s = app.view("")["detail"]

        # Valid multi-step key batch runs in one iTerm2 call and pauses before Enter.
        echo = app.act(dict(s, action="keys", steps=[
            {"action": "type", "text": "hello"},
            {"action": "backspace"},
            {"action": "type", "text": "p"},
            {"action": "enter"},
        ]))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["action"], "keys")
        self.assertEqual(sent[0]["steps"], [
            {"text": "hello", "paste": False, "pause": False},
            {"text": "\x7f", "paste": False, "pause": False},
            {"text": "p", "paste": False, "pause": False},
            {"text": "\r", "paste": False, "pause": True},
        ])
        self.assertIn("revision", echo)

        # Prompt screens must reject batched keys so nothing can auto-approve.
        pane["screen"] = "Do you want to proceed?"
        s = app.view("")["detail"]
        with self.assertRaises(ValueError):
            app.act(dict(s, action="keys", steps=[{"action": "type", "text": "y"}, {"action": "enter"}]))

        # Invalid batch shapes and unsafe control chars are rejected before discovery.
        discover.reset_mock()
        for bad in [[], [{"action": "reply", "text": "hi"}], [{"action": "type", "text": "a\nb"}],
                    [{"action": "type", "text": "x"}] * 33]:
            with self.assertRaises(ValueError):
                app.act(dict(s, action="keys", steps=bad))
        discover.assert_not_called()

    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_line_mode_terminal_guards(self, discover, bridge):
        session = dict(id="claude-4", tty="/dev/ttys004", pid=4, messages=[], updated=0,
                       cwd="/tmp", status="idle")
        discover.side_effect = lambda: [session.copy()]
        pane = dict(screen="Do you want to proceed?\n[y/n] ", pane="terminal:1:/dev/ttys004",
                    terminal="Terminal", inputMode="line")
        sent = []

        def send(**request):
            if request["action"] == "scan":
                return {"terminals": {session["tty"]: dict(pane)}}
            sent.append(request)
            pane["screen"] += (request.get("text") or "") + "\n"
            return {"ok": True, "screen": pane["screen"], "cols": 80, "rows": 24}

        bridge.side_effect = send
        app = Flagstop()
        s = app.view("")["detail"]
        self.assertEqual(s["terminal"], "Terminal")
        self.assertEqual(s["inputMode"], "line")

        # Raw non-Return keystrokes, paste and batches are rejected on line-mode terminals.
        for bad in (dict(action="type", text="y"), dict(action="down"), dict(action="paste", text="hi"),
                    dict(action="keys", steps=[{"action": "type", "text": "y"}])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                app.act(dict(s, **bad))
        self.assertEqual(sent, [])

        # Explicit line submission (including empty Return) and enter are allowed with a fresh revision.
        res = app.act(dict(s, action="line", text="y"))
        self.assertEqual(sent[-1]["action"], "line")
        self.assertEqual(sent[-1]["text"], "y")
        res = app.act(dict(s, action="line", text="", revision=res["revision"]))
        self.assertEqual(sent[-1]["text"], "")
        app.act(dict(s, action="enter", revision=res["revision"]))
        self.assertEqual(sent[-1]["action"], "type")
        self.assertEqual(sent[-1]["text"], "\r")

        # Unsafe control characters in line input are rejected before discovery.
        discover.reset_mock()
        for bad_text in ("a\nb", "\x03", "\x1b[A", "a" * 12001):
            with self.assertRaises(ValueError):
                app.act(dict(s, action="line", text=bad_text))
        discover.assert_not_called()

    @patch("flagstop.server.terminate")
    @patch("flagstop.server.iterm")
    @patch("flagstop.server.discover")
    def test_kill(self, discover, bridge, terminate):
        session = dict(id="agy-9", tty="/dev/ttys009", pid=9, messages=[], updated=0,
                       cwd="/tmp", status="working")
        discover.side_effect = lambda: [session.copy()]
        bridge.side_effect = lambda **request: (
            {"terminals": {session["tty"]: {"screen": "busy", "pane": "pane-9"}}}
            if request["action"] == "scan" else {"ok": True})
        app = Flagstop()
        request = dict(action="kill", id="agy-9", tty=session["tty"], pane="pane-9")
        for stale in ({"id": "agy-8"}, {"pane": "pane-8"}, {"tty": "/dev/ttys008"}):
            with self.assertRaises(ValueError):
                app.act(dict(request, **stale))
        terminate.assert_not_called()

        self.assertEqual(app.act(request), {"ok": True})
        terminate.assert_called_once_with(9)
        bridge.assert_called_with(action="close", tty=session["tty"], pane="pane-9")

    def test_terminate(self):
        stubborn = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(30)"
        for code, expected in (("print(flush=True); import time; time.sleep(30)", signal.SIGTERM),
                               (stubborn, signal.SIGKILL)):
            with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE) as child:
                child.stdout.readline()
                # Reap on exit, as the shell that started a real agent would.
                reaper = threading.Thread(target=child.wait)
                reaper.start()
                terminate(child.pid, grace=1)
                reaper.join()
                self.assertEqual(child.returncode, -expected)

    def test_http(self):
        hist = History()
        def request(path, origin):
            client, server = socket.socketpair()
            def serve():
                with server:
                    Handler(server, ("127.0.0.1", 1234),
                            SimpleNamespace(server_port=8765, app=Flagstop(), history=hist))
            with client:
                client.sendall(f"GET {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nOrigin: {origin}\r\n"
                               "X-Flagstop: 1\r\n\r\n".encode())
                thread = threading.Thread(target=serve)
                thread.start()
                chunks = []
                while chunk := client.recv(8192):
                    chunks.append(chunk)
                thread.join()
                return b"".join(chunks)
        origin = "http://127.0.0.1:8765"
        self.assertIn(b"200 OK", request("/", origin))
        self.assertIn(b"200 OK", request("/stats.mjs", origin))
        self.assertIn(b"200 OK", request("/terminal.mjs", origin))
        self.assertIn(b"403 Forbidden", request("/api/sessions", "https://example.org"))
        self.assertIn(b"403 Forbidden", request("/api/terminal?id=a", "https://example.org"))
        self.assertIn(b"403 Forbidden", request("/api/stats", "https://example.org"))
        with patch("flagstop.server.discover", return_value=[]):
            body = request("/api/sessions", origin).split(b"\r\n\r\n")[1]
            self.assertEqual(json.loads(body)["sessions"], [])
        body = request("/api/terminal?id=missing&pane=p&tty=/dev/ttys001", origin).split(b"\r\n\r\n")[1]
        self.assertTrue(json.loads(body)["stale"])
        with patch.object(hist, "scan"):
            resp = request("/api/stats?period=7d", origin)
            self.assertIn(b"200 OK", resp)
            stats = json.loads(resp.split(b"\r\n\r\n")[1])
            self.assertEqual(stats["period"], "7d")
            self.assertEqual(len(stats["buckets"]), 7)
            self.assertIn(b"400 Bad Request", request("/api/stats?period=bogus", origin))


if __name__ == "__main__":
    unittest.main()
