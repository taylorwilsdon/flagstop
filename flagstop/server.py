"""Flagstop — one local process, no persistent server state."""
import argparse
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import threading
import time
import webbrowser
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import git_info, launch, subagents, terminals
from .history import History
from .limits import Limits
from .sessions import discover
from .unfinished import Unfinished

ROOT = Path(__file__).resolve().parent
FILES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
         "/html.mjs": ("html.mjs", "text/javascript"), "/git.mjs": ("git.mjs", "text/javascript"),
         "/markdown.mjs": ("markdown.mjs", "text/javascript"),
         "/terminal.mjs": ("terminal.mjs", "text/javascript"),
         "/models.mjs": ("models.mjs", "text/javascript"),
         "/stats.mjs": ("stats.mjs", "text/javascript"),
         "/unfinished.mjs": ("unfinished.mjs", "text/javascript"),
         "/vendor/markdown-it.mjs": ("vendor/markdown-it.mjs", "text/javascript"),
         "/app.js": ("app.js", "text/javascript"), "/mark.svg": ("mark.svg", "image/svg+xml")}
THEME_KEYS = ("bg", "fg", "bold", "cursor", "selection", "selectedText",
              "accent", "blue", "green", "yellow", "red")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
HOST = socket.gethostname().split(".")[0]
PROMPT = re.compile(
    r"esc(?:ape)? to (?:cancel|deny|go back)|enter to (?:confirm|select|accept)|"
    r"(?:would you like to|do you want to) (?:run|allow|proceed|execute|apply|make)|"
    r"(?:allow|approve) (?:once|always|this|for this)|waiting for (?:your |user )?(?:input|approval)|"
    r"\[y/n\]|\(y/n\)|[❯›>]\s*1\.\s*yes", re.I)
BUSY = re.compile(r"esc(?:ape)? to (?:interrupt|stop)|ctrl\+c to interrupt", re.I)
KEYS = {
    "up": "\x1b[A", "down": "\x1b[B", "right": "\x1b[C", "left": "\x1b[D",
    "home": "\x1b[H", "end": "\x1b[F", "delete": "\x1b[3~", "backspace": "\x7f",
    "pageup": "\x1b[5~", "pagedown": "\x1b[6~", "escape": "\x1b", "enter": "\r",
    "tab": "\t", "backtab": "\x1b[Z", "wordleft": "\x1bb", "wordright": "\x1bf",
    **{"ctrl-" + chr(96 + n): chr(n) for n in range(1, 27)},
}


def iterm(**request):
    return terminals.dispatch(**request)


def terminate(pid, grace=5):
    """Let an agent save its state and stop its children. Force it if it won't exit."""
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/PID", str(pid), "/T"], capture_output=True, timeout=3, creationflags=flags)
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline and terminals.process_alive(pid):
            time.sleep(0.1)
        if terminals.process_alive(pid):
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=3, creationflags=flags)
        return
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            time.sleep(0.1)
            os.kill(pid, 0)
        os.kill(pid, signal.SIGKILL)


def clean_theme(raw):
    if not isinstance(raw, dict):
        return None
    theme = {k: raw[k].lower() for k in THEME_KEYS
             if isinstance(raw.get(k), str) and HEX_COLOR.match(raw[k])}
    return theme or None


def update_screen(target, screen):
    tail = "\n".join(screen.rstrip().splitlines()[-12:])
    target.update(screen=screen, prompt=bool(PROMPT.search(tail)),
                  revision=hashlib.sha256(screen.encode()).hexdigest()[:16])
    return tail


def apply_terminal_meta(target, terminal, themes=None):
    for key in ("cols", "rows"):
        value = terminal.get(key)
        if isinstance(value, int) and value > 0:
            target[key] = value
    if "processing" in terminal:
        target["processing"] = bool(terminal["processing"])
    if isinstance(terminal.get("terminal"), str) and terminal["terminal"]:
        target["terminal"] = terminal["terminal"]
    if terminal.get("inputMode") in ("raw", "line"):
        target["inputMode"] = terminal["inputMode"]
    pane = target.get("pane") or terminal.get("pane")
    if pane and themes is not None:
        theme = clean_theme(terminal.get("theme"))
        if theme:
            themes[pane] = theme
        if pane in themes:
            target["theme"] = themes[pane]


def decorate(session, terminal, themes=None):
    session["pane"] = terminal.get("pane")
    screen = update_screen(session, terminal.get("screen") or "")
    apply_terminal_meta(session, terminal, themes)
    if session["pane"] and "inputMode" not in session:
        session["inputMode"] = "raw"
    messages = session["messages"]
    if session["status"] != "shell":
        if session["prompt"]:
            session["status"] = "waiting"
        elif BUSY.search(screen):
            session["status"] = "working"
        elif session["status"] == "idle":
            last = next((m for m in reversed(messages) if m["role"] != "tool"), None)
            if last and last["role"] == "assistant" and last["text"].rstrip("*_ ").endswith("?"):
                session["status"] = "waiting"
    clean_cwd = session["cwd"].rstrip("/\\") or session["cwd"]
    session["project"] = os.path.basename(clean_cwd) or clean_cwd
    home = str(Path.home())
    flags = re.I if os.name == "nt" else 0
    session["cwd"] = re.sub(f"^{re.escape(home)}(?=[/\\\\]|$)", "~", session["cwd"], count=1, flags=flags)
    if session["status"] != "working":
        session["activity"] = ""


ORDER = ["waiting", "working", "idle", "shell", "unknown"]


class Flagstop:
    def __init__(self):
        self.lock = threading.Lock()
        self.expiry = 0
        self.sessions = []
        self.error = None
        self.git = git_info.Git()
        self.directories = {}
        self.git_views = {}
        self.themes = {}
        self.action_seq = 0
        self.merging = threading.Lock()
        self.unfinished = Unfinished()

    def live(self):
        with self.lock:
            return {s["sid"] for s in self.sessions if s["sid"]}

    def refresh(self, only_tty=None):
        self.sessions = discover()
        self.directories = {s["id"]: s["cwd"] for s in self.sessions}
        ttys = [s["tty"] for s in self.sessions]
        if only_tty is not None:
            scan_ttys = [t for t in ttys if t == only_tty]
            result = iterm(action="scan", ttys=scan_ttys, light=True) if scan_ttys else {}
        else:
            result = iterm(action="scan", ttys=ttys, cachedThemes=list(self.themes)) if ttys else {}
        self.error = result.get("error")
        for session in self.sessions:
            decorate(session, result.get("terminals", {}).get(session["tty"], {}), self.themes)
        if only_tty is None:
            live_panes = {s["pane"] for s in self.sessions if s.get("pane")}
            self.themes = {k: v for k, v in self.themes.items() if k in live_panes}
        self.sessions.sort(key=lambda s: (ORDER.index(s["status"]), -s["updated"]))
        self.expiry = time.monotonic() + 1.5

    def terminal(self, sid, pane, tty, revision=""):
        if not sid or not pane or not tty:
            return {"stale": True}
        with self.lock:
            match = next((s for s in self.sessions
                          if s["id"] == sid and s.get("pane") == pane and s.get("tty") == tty), None)
            if not match:
                return {"stale": True}
            seq = self.action_seq
            need_theme = pane not in self.themes
            cached_theme = self.themes.get(pane)
        # Keep fast single-pane reads outside self.lock so they don't block other endpoints.
        result = iterm(action="read", tty=tty, pane=pane, needTheme=need_theme)
        if result.get("error"):
            return {"stale": True, "error": result["error"]}
        screen = result.get("screen") or ""
        payload = {"pane": pane}
        tail = update_screen(payload, screen)
        cleaned = clean_theme(result.get("theme"))
        theme = cleaned or cached_theme
        with self.lock:
            if cleaned:
                self.themes[pane] = cleaned
            if self.action_seq == seq:
                match = next((s for s in self.sessions
                              if s["id"] == sid and s.get("pane") == pane and s.get("tty") == tty), None)
                if match:
                    update_screen(match, screen)
                    apply_terminal_meta(match, result, self.themes)
                    if match["status"] != "shell":
                        if match["prompt"]:
                            match["status"] = "waiting"
                        elif BUSY.search(tail):
                            match["status"] = "working"
        unchanged = bool(revision and payload["revision"] == revision)
        response = {
            "unchanged": unchanged,
            "revision": payload["revision"],
            "prompt": payload["prompt"],
            "processing": bool(result.get("processing")),
        }
        for key in ("cols", "rows"):
            value = result.get(key)
            if isinstance(value, int) and value > 0:
                response[key] = value
        if theme:
            response["theme"] = theme
        if not unchanged:
            response["screen"] = screen
        return response

    def view(self, selected, refresh_git=False):
        with self.lock:
            if time.monotonic() > self.expiry:
                self.refresh()
            self.git_views = self.git.views(self.directories.values(), refresh_git)
            items, detail = [], None
            for session in self.sessions:
                items.append({k: v for k, v in session.items()
                              if k not in ("screen", "messages", "theme", "_log")})
                info = self.git_views.get(self.directories[session["id"]])
                if info:
                    trees = info["trees"]
                    items[-1]["git"] = dict(trees[0], count=len(trees), repo=info["repo"])
                # A new session has no conversation ID until its first message. Follow it.
                if (session["id"] == selected or (not selected and detail is None)
                        or (selected.endswith("-") and session["id"].startswith(selected))):
                    detail = dict(session, git=info)
            result = dict(host=HOST, error=self.error, sessions=items, detail=detail,
                          gitLoading=self.git.loading())
        # Child logs change independently. Only inspect the selected session, outside the input lock.
        if detail:
            detail["subagents"] = subagents.recent(detail, detail.pop("_log", None))
        return result

    def merge(self, data):
        sid, revision, method = data.get("id"), data.get("revision"), data.get("method")
        if not isinstance(sid, str) or not isinstance(method, str):
            raise ValueError("Invalid merge request.")
        if not self.merging.acquire(blocking=False):
            raise ValueError("A merge is already in progress.")
        repo = None
        try:
            with self.lock:
                cwd = self.directories.get(sid)
                info = self.git_views.get(cwd)
                git_info.candidate(info, revision, method)
                repo = info["repo"]
            # Do not hold up session discovery or terminal input during GitHub calls.
            remote = git_info.pulls(repo)
            with self.lock:
                self.refresh()
                s = next((s for s in self.sessions if s["id"] == sid), None)
                if (not s or self.directories[sid] != cwd or not s["pane"] or s["status"] == "shell"
                        or s["pane"] != data.get("pane") or s["tty"] != data.get("tty")):
                    raise ValueError("Session changed or is read-only. Merge cancelled.")
            local = git_info.checkout(cwd)
            fresh = git_info.describe(local, remote) if local and local["repo"] == repo else None
            pr = git_info.candidate(fresh, revision, method)
            return git_info.merge(pr, method)
        finally:
            if repo:
                with self.lock:
                    self.git.invalidate(repo)
                    self.git_views = {k: v for k, v in self.git_views.items() if v["repo"] != repo}
            self.merging.release()

    def resume(self, sid):
        """Build the command that reopens a closed Claude session in its own directory."""
        cwd = self.unfinished.directory(sid)
        with self.lock:
            self.refresh()
        if sid in self.live():
            raise ValueError("That session is already open.")
        if os.name == "nt":
            path, argv = launch.spec("claude", cwd, resume=sid)
            return launch.command("claude", cwd, resume=sid), path, argv
        return launch.command("claude", cwd, resume=sid)

    def launch(self, data):
        extra = {}
        if data.get("resume"):
            resumed = self.resume(data["resume"])
            if isinstance(resumed, tuple):
                command, extra["cwd"], extra["argv"] = resumed
            else:
                command = resumed
        elif os.name == "nt":
            path, argv = launch.spec(data.get("agent"), data.get("cwd"), data.get("model"), data.get("effort"))
            command = launch.command(data.get("agent"), data.get("cwd"), data.get("model"), data.get("effort"))
            extra.update(cwd=path, argv=argv)
        else:
            command = launch.command(data.get("agent"), data.get("cwd"), data.get("model"), data.get("effort"))
        target = data.get("terminal")
        kwargs = dict(action="launch", command=command, **extra)
        if target:
            if not isinstance(target, str) or target not in terminals.BACKENDS:
                raise ValueError("That terminal is not available.")
            kwargs["terminal"] = target
        result = iterm(**kwargs)
        self.expiry = 0
        return result

    def target(self, data):
        """Rediscover and return the session a request names. The caller holds self.lock."""
        self.action_seq += 1
        self.refresh(only_tty=data.get("tty") if isinstance(data.get("tty"), str) else None)
        self.expiry = 0
        s = next((s for s in self.sessions if s["id"] == data.get("id")), None)
        if not s or not s["pane"] or s["pane"] != data.get("pane") or s["tty"] != data.get("tty"):
            raise ValueError("Session changed or terminal is unavailable. Nothing sent.")
        return s

    def kill(self, data):
        with self.lock:
            s = self.target(data)
        # Waiting for the exit must not stall other requests.
        terminate(s["pid"])
        result = iterm(action="close", tty=s["tty"], pane=s["pane"])
        self.expiry = 0
        return result

    def act(self, data):
        action = data.get("action")
        text = data.get("text", "")
        steps = None
        if not isinstance(action, str):
            raise ValueError("Unknown action.")
        if action == "kill":
            return self.kill(data)
        if action in KEYS:
            text = KEYS[action]
            action = "type"
        elif action in ("reply", "type", "paste"):
            if (not isinstance(text, str) or not text or len(text) > 12000
                    or re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\ud800-\udfff]", text)
                    or (action == "type" and "\n" in text) or (action == "reply" and not text.strip())):
                raise ValueError("Use plain text up to 12,000 characters.")
        elif action == "line":
            if (not isinstance(text, str) or len(text) > 12000
                    or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", text)):
                raise ValueError("Use plain text up to 12,000 characters.")
        elif action == "keys":
            raw_steps = data.get("steps")
            if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= 32:
                raise ValueError("Invalid key batch.")
            steps, total = [], 0
            for item in raw_steps:
                if not isinstance(item, dict) or not isinstance(item.get("action"), str):
                    raise ValueError("Unknown action.")
                sa, st = item["action"], item.get("text", "")
                if sa in KEYS:
                    steps.append({"text": KEYS[sa], "paste": False, "pause": sa == "enter"})
                elif sa in ("type", "paste"):
                    if (not isinstance(st, str) or not st
                            or re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\ud800-\udfff]", st)
                            or (sa == "type" and "\n" in st)):
                        raise ValueError("Use plain text up to 12,000 characters.")
                    total += len(st)
                    if total > 12000:
                        raise ValueError("Use plain text up to 12,000 characters.")
                    steps.append({"text": st, "paste": sa == "paste", "pause": False})
                else:
                    raise ValueError("Unknown action.")
            text = ""
        elif action == "focus":
            text = ""
        else:
            raise ValueError("Unknown action.")
        with self.lock:
            s = self.target(data)
            if action != "focus":
                if s["status"] == "shell":
                    raise ValueError("Claude is in shell mode. Return to the chat first.")
                if action in ("reply", "keys") and s["prompt"]:
                    raise ValueError("Review the terminal prompt before replying.")
                if action != "reply" and data.get("revision") != s["revision"]:
                    raise ValueError("The terminal changed. Check the current prompt.")
                if (s.get("inputMode") == "line"
                        and action in ("type", "paste", "keys")
                        and not (action == "type" and text == "\r")):
                    raise ValueError("This terminal only supports full-line input from Flagstop.")
            kwargs = dict(action=action, pid=s["pid"], pane=s["pane"], tty=s["tty"],
                          text=text, screen=s["screen"])
            if steps is not None:
                kwargs["steps"] = steps
            result = iterm(**kwargs)
            if "screen" in result:
                update_screen(result, result["screen"])
                update_screen(s, result["screen"])
                apply_terminal_meta(s, result, self.themes)
            return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data, status=200, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        path = urlsplit(self.path)
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            return self.respond({}, 403)
        if origin and origin != "http://" + host:
            return self.respond({}, 403)
        if self.command == "GET" and path.path in FILES:
            name, mime = FILES[path.path]
            return self.respond((ROOT / "web" / name).read_bytes(), mime=mime)
        if self.headers.get("X-Flagstop") != "1":
            return self.respond({}, 403)
        if self.command == "GET" and path.path == "/api/sessions":
            params = parse_qs(path.query)
            return self.respond(self.server.app.view(params.get("id", [""])[0], params.get("git") == ["1"]))
        if self.command == "GET" and path.path == "/api/terminal":
            params = parse_qs(path.query)
            return self.respond(self.server.app.terminal(
                params.get("id", [""])[0],
                params.get("pane", [""])[0],
                params.get("tty", [""])[0],
                params.get("rev", [""])[0],
            ))
        if self.command == "GET" and path.path == "/api/usage":
            return self.respond(self.server.history.summary())
        if self.command == "GET" and path.path == "/api/limits":
            refresh = parse_qs(path.query).get("refresh") == ["1"]
            return self.respond(self.server.limits.summary(refresh))
        if self.command == "GET" and path.path == "/api/stats":
            query = parse_qs(path.query)
            period = query.get("period", ["30d"])[0] or "30d"
            agent = query.get("agent", [""])[0]
            return self.respond(self.server.history.stats(period=period, agent=agent))
        if self.command == "GET" and path.path == "/api/unfinished":
            app, refresh = self.server.app, parse_qs(path.query).get("refresh") == ["1"]
            return self.respond(app.unfinished.summary(app.live(), refresh))
        if self.command == "GET" and path.path == "/api/launch":
            return self.respond(launch.options())
        if self.command == "POST" and path.path in ("/api/action", "/api/launch", "/api/merge", "/api/unfinished"):
            if origin != "http://" + host or self.headers.get_content_type() != "application/json":
                return self.respond({}, 403)
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 64000:
                return self.respond({}, 413)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                return self.respond({}, 400)
            app = self.server.app
            handle = {"/api/action": app.act, "/api/launch": app.launch, "/api/merge": app.merge,
                      "/api/unfinished": lambda _: app.unfinished.review(app.live())}[path.path]
            result = handle(data)
            return self.respond(result, 409 if result.get("error") else 200)
        self.respond({}, 404)

    def handle_request(self):
        try:
            self.dispatch()
        except ValueError as exc:
            self.respond({"error": str(exc)}, 400)
        except (RuntimeError, subprocess.TimeoutExpired, OSError):
            self.respond({"error": "Could not refresh local sessions."}, 503)

    do_GET = do_POST = handle_request


def main():
    parser = argparse.ArgumentParser(prog="flagstop", description=__doc__)
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--open", action="store_true", help="Open Flagstop in your browser")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.app = Flagstop()
        server.history = History()
        server.limits = Limits()
        print(f"Flagstop at {url}   ·   Ctrl+C to stop", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
