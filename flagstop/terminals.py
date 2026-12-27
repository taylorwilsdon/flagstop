"""Multi-terminal bridge for macOS, Linux and Windows terminals."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
IS_WIN = sys.platform == "win32"

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
BACKENDS = ("terminal", "iterm", "tmux", "wezterm", "kitty", "wt", "console", "desktop")
LABELS = {
    "terminal": "Terminal",
    "iterm": "iTerm2",
    "tmux": "tmux",
    "wezterm": "WezTerm",
    "kitty": "Kitty",
    "wt": "Windows Terminal",
    "console": "Console",
    "desktop": "Terminal",
}
TTY_RE = re.compile(r"^/dev/(?:ttys\d+|pts/\d+|tty\d+)$")
WINCON_TTY_RE = re.compile(r"^(wincon|wt):(\d+)$")
WEZTERM_WIN_TTY_RE = re.compile(r"^wezterm:(\d+)$")
TMUX_PANE_RE = re.compile(r"^%\d+$")
DIGITS_RE = re.compile(r"^\d+$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
KITTY_COLOR_MAP = {
    "background": "bg",
    "foreground": "fg",
    "cursor": "cursor",
    "selection_background": "selection",
    "selection_foreground": "selectedText",
    "color1": "red",
    "color2": "green",
    "color3": "yellow",
    "color4": "blue",
    "color6": "accent",
}


def _subproc_kwargs():
    kwargs = {"encoding": "utf-8", "errors": "replace"}
    if IS_WIN and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def find_bin(name, extra=()):
    found = shutil.which(name)
    if found:
        return found
    defaults = ()
    if IS_MAC:
        defaults = (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}")
    elif IS_LINUX:
        defaults = (f"/usr/bin/{name}", f"/usr/local/bin/{name}", str(HOME / ".local/bin" / name), f"/snap/bin/{name}")
    for candidate in (*defaults, *extra):
        if os.path.isfile(candidate) and (IS_WIN or os.access(candidate, os.X_OK)):
            return candidate
    return ""


def app_exists(paths):
    return any(Path(p).exists() for p in paths)


def process_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 1:
        return False
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        try:
            code = wintypes.DWORD(0)
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259)
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def foreground_linux(pid, proc_root=Path("/proc")):
    try:
        stat_text = (proc_root / str(pid) / "stat").read_text(errors="replace")
        fields = stat_text[stat_text.rindex(")") + 2:].split()
        state, pgrp, tpgid = fields[0], int(fields[2]), int(fields[5])
        return tpgid > 0 and pgrp == tpgid and state not in ("T", "t", "X", "Z")
    except (OSError, ValueError, IndexError):
        return False


def foreground(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 1:
        return False
    if IS_LINUX:
        return foreground_linux(pid)
    if IS_WIN:
        return process_alive(pid)
    try:
        out = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "stat="],
                             capture_output=True, text=True, timeout=2)
        if out.returncode != 0:
            return False
        stat_str = out.stdout.strip()
        return "+" in stat_str and not re.search(r"[TXZ]", stat_str)
    except (OSError, subprocess.SubprocessError):
        return False


def pids_to_ttys(pids, proc_root=Path("/proc")):
    clean = sorted({int(p) for p in pids if isinstance(p, int) and p > 0})
    if not clean or IS_WIN:
        return {}
    if IS_LINUX:
        mapping = {}
        for pid in clean:
            with suppress(OSError):
                fd0 = os.readlink(proc_root / str(pid) / "fd" / "0")
                if TTY_RE.fullmatch(fd0):
                    mapping[pid] = fd0
        return mapping
    try:
        out = subprocess.run(["/bin/ps", "-p", ",".join(map(str, clean)), "-o", "pid=,tty="],
                             capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return {}
    mapping = {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and re.fullmatch(r"(?:ttys\d+|pts/\d+|tty\d+)", parts[1]):
            mapping[int(parts[0])] = "/dev/" + parts[1]
    return mapping


def normalize_screen(raw, rows=0):
    if not raw:
        return ""
    text = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    if text.endswith("\n"):
        text = text[:-1]
    if rows > 0:
        lines = text.split("\n")
        if len(lines) > rows:
            text = "\n".join(lines[-rows:])
    return text


def jxa(request, timeout=8):
    if not IS_MAC:
        return {"error": "Terminal and iTerm2 automation are only available on macOS."}
    try:
        output = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(ROOT / "iterm.js")],
                                input=json.dumps(request), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        if output.returncode == 0 and output.stdout.strip():
            return json.loads(output.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return {"error": "Cannot reach Terminal or iTerm2. Check macOS Privacy & Security → Automation."}


def activate_app(name):
    if IS_MAC:
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["/usr/bin/open", "-a", name], capture_output=True, timeout=3)
    elif IS_LINUX:
        wmctrl = shutil.which("wmctrl")
        if wmctrl:
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run([wmctrl, "-x", "-a", name.lower()], capture_output=True, timeout=2)


def perform_raw(label, read_fn, write_fn, verify_fn, request):
    if not foreground(request.get("pid")):
        return {"error": "Agent is no longer in the foreground."}
    before = read_fn()
    if not before or before.get("error"):
        return before or {"error": f"This {label} pane has closed."}
    if before.get("screen", "") != request.get("screen", ""):
        return {"error": "The prompt changed. Review it before sending input."}

    action = request.get("action")
    if action == "line":
        text = (request.get("text") or "") + "\r"
        if not write_fn(text):
            return {"error": f"Could not write to {label}."}
        time.sleep(0.03)
        after = read_fn() or {}
        out = {"ok": True, "screen": after.get("screen", "")}
        for k in ("cols", "rows"):
            if isinstance(after.get(k), int) and after[k] > 0:
                out[k] = after[k]
        return out

    if action == "keys":
        steps = request.get("steps")
        if not isinstance(steps, list) or not steps:
            return {"error": "Unknown action."}
        for idx, step in enumerate(steps):
            if step.get("pause") and idx > 0:
                time.sleep(0.015)
            chunk = ("\x1b[200~" + step["text"] + "\x1b[201~") if step.get("paste") else step["text"]
            if not write_fn(chunk):
                return {"error": f"Could not write to {label}."}
        time.sleep(0.03)
        after = read_fn() or {}
        out = {"ok": True, "screen": after.get("screen", "")}
        for k in ("cols", "rows"):
            if isinstance(after.get(k), int) and after[k] > 0:
                out[k] = after[k]
        return out

    paste = action in ("paste", "reply")
    if not paste and action != "type":
        return {"error": "Unknown action."}
    chunk = ("\x1b[200~" + request["text"] + "\x1b[201~") if paste else request["text"]
    if not write_fn(chunk):
        return {"error": f"Could not write to {label}."}
    if action != "reply":
        time.sleep(0.03)
        after = read_fn() or {}
        out = {"ok": True, "screen": after.get("screen", "")}
        for k in ("cols", "rows"):
            if isinstance(after.get(k), int) and after[k] > 0:
                out[k] = after[k]
        return out

    time.sleep(0.15)
    if not foreground(request.get("pid")) or not verify_fn():
        return {"error": f"Terminal changed during paste. Check the draft in {label}."}
    if not write_fn("\r"):
        return {"error": f"Could not submit reply in {label}. Check the draft."}
    return {"ok": True}


# --- tmux ---

def tmux_bin():
    return find_bin("tmux")


def tmux_has_server():
    if IS_WIN or not tmux_bin():
        return False
    if os.environ.get("TMUX"):
        return True
    uid = os.getuid()
    dirs = [Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{uid}"]
    if os.environ.get("TMUX_TMPDIR"):
        dirs.append(Path("/tmp") / f"tmux-{uid}")
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        dirs.append(Path(xdg) / f"tmux-{uid}")
    for base in dirs:
        with suppress(OSError):
            for entry in base.iterdir():
                if stat.S_ISSOCK(entry.stat().st_mode):
                    return True
    return False


def tmux_run(args, timeout=4):
    binary = tmux_bin()
    if not binary:
        return None
    try:
        return subprocess.run([binary, *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def tmux_panes():
    if not tmux_has_server():
        return []
    fmt = "#{pane_tty}\t#{pane_id}\t#{pane_width}\t#{pane_height}\t#{window_id}\t#{session_id}"
    res = tmux_run(["list-panes", "-a", "-F", fmt])
    if not res or res.returncode != 0:
        return []
    panes = []
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 6:
            continue
        tty, pane_id, width, height, window_id, session_id = parts[:6]
        if not TTY_RE.fullmatch(tty) or not TMUX_PANE_RE.fullmatch(pane_id):
            continue
        panes.append({
            "tty": tty,
            "pane_id": pane_id,
            "cols": int(width) if width.isdigit() else 0,
            "rows": int(height) if height.isdigit() else 0,
            "window_id": window_id,
            "session_id": session_id,
        })
    return panes


def tmux_capture(pane_id, rows=0):
    res = tmux_run(["capture-pane", "-p", "-t", pane_id])
    if not res or res.returncode != 0:
        return None
    return normalize_screen(res.stdout, rows)


def tmux_write(pane_id, text):
    raw = text.encode("utf-8")
    for offset in range(0, len(raw), 512):
        hex_bytes = [f"{b:02x}" for b in raw[offset:offset + 512]]
        res = tmux_run(["send-keys", "-t", pane_id, "-H", *hex_bytes], timeout=4)
        if not res or res.returncode != 0:
            return False
    return True


def tmux_scan(ttys):
    want = set(ttys)
    found = {}
    if not want:
        return found
    for pane in tmux_panes():
        tty = pane["tty"]
        if tty not in want or tty in found:
            continue
        screen = tmux_capture(pane["pane_id"], pane["rows"])
        if screen is None:
            continue
        info = {
            "pane": "tmux:" + pane["pane_id"],
            "screen": screen,
            "terminal": "tmux",
            "inputMode": "raw",
        }
        if pane["cols"] > 0:
            info["cols"] = pane["cols"]
        if pane["rows"] > 0:
            info["rows"] = pane["rows"]
        found[tty] = info
        if len(found) >= len(want):
            break
    return found


def tmux_action(request):
    raw_pane = request.get("pane", "")
    pane_id = raw_pane[5:] if raw_pane.startswith("tmux:") else ""
    if not TMUX_PANE_RE.fullmatch(pane_id):
        return {"error": "This tmux pane has closed."}

    def find_pane():
        for pane in tmux_panes():
            if pane["pane_id"] == pane_id and pane["tty"] == request.get("tty"):
                return pane
        return None

    pane = find_pane()
    if not pane:
        return {"ok": True} if request.get("action") == "close" else {"error": "This tmux pane has closed."}

    action = request.get("action")
    if action == "read":
        screen = tmux_capture(pane_id, pane["rows"])
        if screen is None:
            return {"error": "This tmux pane has closed."}
        info = {"pane": raw_pane, "screen": screen, "terminal": "tmux", "inputMode": "raw"}
        if pane["cols"] > 0:
            info["cols"] = pane["cols"]
        if pane["rows"] > 0:
            info["rows"] = pane["rows"]
        return info

    if action == "focus":
        tmux_run(["select-window", "-t", pane["window_id"]])
        tmux_run(["select-pane", "-t", pane_id])
        clients = tmux_run(["list-clients", "-t", pane["session_id"], "-F", "#{client_tty}"])
        if clients and clients.returncode == 0:
            for client_tty in clients.stdout.splitlines():
                if TTY_RE.fullmatch(client_tty.strip()):
                    focus_host_tty(client_tty.strip())
                    break
        return {"ok": True}

    if action == "close":
        tmux_run(["kill-pane", "-t", pane_id])
        return {"ok": True}

    def read_now():
        current = find_pane()
        if not current:
            return None
        screen = tmux_capture(pane_id, current["rows"])
        if screen is None:
            return None
        return {"screen": screen, "cols": current["cols"], "rows": current["rows"]}

    return perform_raw("tmux", read_now, lambda text: tmux_write(pane_id, text),
                       lambda: find_pane() is not None, request)


def tmux_launch(command):
    if not tmux_has_server():
        return {"error": "tmux is not running."}
    res = tmux_run(["new-window", "-P", "-F", "#{pane_id}\t#{pane_tty}"])
    if not res or res.returncode != 0:
        return {"error": "Could not open a new tmux window."}
    parts = res.stdout.strip().split("\t")
    if len(parts) < 2 or not TMUX_PANE_RE.fullmatch(parts[0]) or not TTY_RE.fullmatch(parts[1]):
        return {"error": "Could not identify the new tmux pane."}
    if not tmux_write(parts[0], command + "\r"):
        return {"error": "Could not start the session in tmux."}
    return {"tty": parts[1], "terminal": "tmux"}


# --- WezTerm ---

def wezterm_bin():
    if IS_WIN:
        extras = [
            r"C:\Program Files\WezTerm\wezterm.exe",
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/WezTerm/wezterm.exe"),
        ]
        return find_bin("wezterm", extras)
    return find_bin("wezterm", (
        "/Applications/WezTerm.app/Contents/MacOS/wezterm",
        str(HOME / "Applications/WezTerm.app/Contents/MacOS/wezterm"),
    ))


def _is_socket_file(path):
    if IS_WIN:
        return os.path.lexists(path)
    with suppress(OSError):
        return stat.S_ISSOCK(os.stat(path).st_mode)
    return False


def wezterm_sockets():
    sockets = {}
    env_sock = os.environ.get("WEZTERM_UNIX_SOCKET", "")
    if env_sock and _is_socket_file(env_sock):
        sockets[Path(env_sock).name] = env_sock
    dirs = [HOME / ".local/share/wezterm"]
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        dirs.append(Path(xdg) / "wezterm")
    for directory in dirs:
        with suppress(OSError):
            for entry in sorted(directory.iterdir(), reverse=True):
                if not entry.name.startswith("gui-sock-"):
                    continue
                suffix = entry.name[len("gui-sock-"):]
                if suffix.isdigit() and not process_alive(int(suffix)):
                    continue
                if _is_socket_file(entry):
                    sockets.setdefault(entry.name, str(entry))
    return sockets


def wezterm_run(sock, args, input_text=None, timeout=4):
    binary = wezterm_bin()
    if not binary:
        return None
    env = dict(os.environ, WEZTERM_UNIX_SOCKET=sock)
    try:
        return subprocess.run([binary, "cli", *args], input=input_text,
                              capture_output=True, text=True, env=env,
                              timeout=timeout, **_subproc_kwargs())
    except (OSError, subprocess.SubprocessError):
        return None


def _wezterm_pane_tty(pane):
    tty = pane.get("tty_name") or ""
    if tty:
        return tty
    if IS_WIN and isinstance(pane.get("pane_id"), int):
        return f"wezterm:{pane['pane_id']}"
    return ""


def wezterm_list(sock):
    res = wezterm_run(sock, ["list", "--format", "json"])
    if not res or res.returncode != 0:
        return []
    try:
        data = json.loads(res.stdout)
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def wezterm_screen(sock, pane_id, rows=0):
    res = wezterm_run(sock, ["get-text", "--pane-id", str(pane_id)])
    if not res or res.returncode != 0:
        return None
    return normalize_screen(res.stdout, rows)


def wezterm_write(sock, pane_id, text):
    res = wezterm_run(sock, ["send-text", "--pane-id", str(pane_id), "--no-paste"], input_text=text)
    return bool(res and res.returncode == 0)


def wezterm_scan(ttys):
    want = set(ttys)
    found = {}
    if not want or not wezterm_bin():
        return found
    for sock_key, sock in wezterm_sockets().items():
        for pane in wezterm_list(sock):
            tty = _wezterm_pane_tty(pane)
            pane_id = pane.get("pane_id")
            if tty not in want or tty in found or not isinstance(pane_id, int):
                continue
            size = pane.get("size") or {}
            cols = int(size.get("cols") or 0)
            rows = int(size.get("rows") or 0)
            screen = wezterm_screen(sock, pane_id, rows)
            if screen is None:
                continue
            info = {
                "pane": f"wezterm:{sock_key}:{pane_id}",
                "screen": screen,
                "terminal": "WezTerm",
                "inputMode": "raw",
            }
            if cols > 0:
                info["cols"] = cols
            if rows > 0:
                info["rows"] = rows
            found[tty] = info
            if len(found) >= len(want):
                return found
    return found


def wezterm_action(request):
    parts = request.get("pane", "").split(":", 2)
    if len(parts) != 3 or parts[0] != "wezterm" or not DIGITS_RE.fullmatch(parts[2]):
        return {"error": "This WezTerm pane has closed."}
    sock_key, pane_id = parts[1], int(parts[2])
    sock = wezterm_sockets().get(sock_key)
    if not sock:
        return {"ok": True} if request.get("action") == "close" else {"error": "WezTerm is unavailable."}

    def find_pane():
        for pane in wezterm_list(sock):
            if pane.get("pane_id") == pane_id and _wezterm_pane_tty(pane) == request.get("tty"):
                return pane
        return None

    pane = find_pane()
    if not pane:
        return {"ok": True} if request.get("action") == "close" else {"error": "This WezTerm pane has closed."}

    action = request.get("action")
    if action == "read":
        size = pane.get("size") or {}
        cols, rows = int(size.get("cols") or 0), int(size.get("rows") or 0)
        screen = wezterm_screen(sock, pane_id, rows)
        if screen is None:
            return {"error": "This WezTerm pane has closed."}
        info = {"pane": request["pane"], "screen": screen, "terminal": "WezTerm", "inputMode": "raw"}
        if cols > 0:
            info["cols"] = cols
        if rows > 0:
            info["rows"] = rows
        return info

    if action == "focus":
        wezterm_run(sock, ["activate-pane", "--pane-id", str(pane_id)])
        activate_app("WezTerm")
        return {"ok": True}

    if action == "close":
        wezterm_run(sock, ["kill-pane", "--pane-id", str(pane_id)])
        return {"ok": True}

    def read_now():
        current = find_pane()
        if not current:
            return None
        size = current.get("size") or {}
        cols, rows = int(size.get("cols") or 0), int(size.get("rows") or 0)
        screen = wezterm_screen(sock, pane_id, rows)
        if screen is None:
            return None
        return {"screen": screen, "cols": cols, "rows": rows}

    return perform_raw("WezTerm", read_now, lambda text: wezterm_write(sock, pane_id, text),
                       lambda: find_pane() is not None, request)


def wezterm_launch(command, cwd=None, argv=None):
    sockets = wezterm_sockets()
    if not sockets or not wezterm_bin():
        return {"error": "WezTerm is not running."}
    sock = next(iter(sockets.values()))
    spawn_args = ["spawn"]
    if IS_WIN and cwd:
        spawn_args += ["--cwd", cwd]
    res = wezterm_run(sock, spawn_args)
    if not res or res.returncode != 0 or not res.stdout.strip().isdigit():
        return {"error": "Could not open a new WezTerm tab."}
    pane_id = int(res.stdout.strip())
    if IS_WIN:
        tty = f"wezterm:{pane_id}"
        text = subprocess.list2cmdline(argv) if argv else command
        if not wezterm_write(sock, pane_id, text + "\r"):
            return {"error": "Could not start the session in WezTerm."}
        return {"tty": tty, "terminal": "WezTerm"}
    tty = ""
    for _ in range(15):
        for pane in wezterm_list(sock):
            if pane.get("pane_id") == pane_id and TTY_RE.fullmatch(pane.get("tty_name") or ""):
                tty = pane["tty_name"]
                break
        if tty:
            break
        time.sleep(0.1)
    if not tty:
        return {"error": "Could not identify the new WezTerm pane."}
    if not wezterm_write(sock, pane_id, command + "\r"):
        return {"error": "Could not start the session in WezTerm."}
    return {"tty": tty, "terminal": "WezTerm"}


# --- Kitty ---

def kitty_bin():
    if IS_WIN:
        return ""
    kitten = find_bin("kitten", (
        "/Applications/kitty.app/Contents/MacOS/kitten",
        str(HOME / "Applications/kitty.app/Contents/MacOS/kitten"),
    ))
    if kitten:
        return kitten
    return find_bin("kitty", (
        "/Applications/kitty.app/Contents/MacOS/kitty",
        str(HOME / "Applications/kitty.app/Contents/MacOS/kitty"),
    ))


def kitty_sockets():
    if IS_WIN:
        return {}
    sockets = {}

    def add(addr):
        key = hashlib.sha256(addr.encode()).hexdigest()[:12]
        sockets.setdefault(key, addr)

    env_addr = os.environ.get("KITTY_LISTEN_ON", "")
    if env_addr:
        add(env_addr)
    uid = os.getuid()
    dirs = [Path("/tmp")]
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir and Path(tmpdir) != Path("/tmp"):
        dirs.append(Path(tmpdir))
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg and Path(xdg) not in dirs:
        dirs.append(Path(xdg))
    for directory in dirs:
        with suppress(OSError):
            for entry in sorted(directory.iterdir()):
                if not entry.name.startswith("kitty"):
                    continue
                with suppress(OSError):
                    st = entry.stat()
                    if stat.S_ISSOCK(st.st_mode) and st.st_uid == uid:
                        add("unix:" + str(entry))
    return sockets


def kitty_run(sock, args, input_text=None, timeout=4):
    binary = kitty_bin()
    if not binary:
        return None
    try:
        return subprocess.run([binary, "@", "--to", sock, *args], input=input_text,
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def kitty_windows(sock):
    res = kitty_run(sock, ["ls"])
    if not res or res.returncode != 0:
        return []
    try:
        os_windows = json.loads(res.stdout)
    except ValueError:
        return []
    if not isinstance(os_windows, list):
        return []
    flat = []
    pids = []
    for os_win in os_windows:
        for tab in os_win.get("tabs") or ():
            for win in tab.get("windows") or ():
                win_id = win.get("id")
                if not isinstance(win_id, int):
                    continue
                win_pids = []
                if isinstance(win.get("pid"), int):
                    win_pids.append(win["pid"])
                for fg in win.get("foreground_processes") or ():
                    if isinstance(fg.get("pid"), int):
                        win_pids.append(fg["pid"])
                pids.extend(win_pids)
                flat.append({
                    "id": win_id,
                    "pids": win_pids,
                    "cols": int(win.get("columns") or 0),
                    "rows": int(win.get("lines") or 0),
                })
    tty_map = pids_to_ttys(pids)
    for item in flat:
        item["tty"] = next((tty_map[p] for p in item["pids"] if p in tty_map), "")
    return flat


def kitty_screen(sock, win_id, rows=0):
    res = kitty_run(sock, ["get-text", "--match", f"id:{win_id}", "--extent", "screen"])
    if not res or res.returncode != 0:
        return None
    return normalize_screen(res.stdout, rows)


def kitty_theme(sock, win_id):
    res = kitty_run(sock, ["get-colors", "--match", f"id:{win_id}"])
    if not res or res.returncode != 0:
        return None
    theme = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in KITTY_COLOR_MAP and HEX_COLOR_RE.fullmatch(parts[1]):
            theme[KITTY_COLOR_MAP[parts[0]]] = parts[1].lower()
    return theme or None


def kitty_write(sock, win_id, text):
    res = kitty_run(sock, ["send-text", "--match", f"id:{win_id}", "--stdin"], input_text=text)
    return bool(res and res.returncode == 0)


def kitty_scan(ttys, cached_themes=(), light=False):
    want = set(ttys)
    found = {}
    if not want or not kitty_bin():
        return found
    cached = set(cached_themes)
    for sock_key, sock in kitty_sockets().items():
        for win in kitty_windows(sock):
            tty = win["tty"]
            if tty not in want or tty in found:
                continue
            screen = kitty_screen(sock, win["id"], win["rows"])
            if screen is None:
                continue
            pane_key = f"kitty:{sock_key}:{win['id']}"
            info = {
                "pane": pane_key,
                "screen": screen,
                "terminal": "Kitty",
                "inputMode": "raw",
            }
            if win["cols"] > 0:
                info["cols"] = win["cols"]
            if win["rows"] > 0:
                info["rows"] = win["rows"]
            if not light and pane_key not in cached:
                theme = kitty_theme(sock, win["id"])
                if theme:
                    info["theme"] = theme
            found[tty] = info
            if len(found) >= len(want):
                return found
    return found


def kitty_action(request):
    parts = request.get("pane", "").split(":", 2)
    if len(parts) != 3 or parts[0] != "kitty" or not DIGITS_RE.fullmatch(parts[2]):
        return {"error": "This Kitty window has closed."}
    sock_key, win_id = parts[1], int(parts[2])
    sock = kitty_sockets().get(sock_key)
    if not sock:
        return {"ok": True} if request.get("action") == "close" else {"error": "Kitty is unavailable."}

    def find_win():
        for win in kitty_windows(sock):
            if win["id"] == win_id and win["tty"] == request.get("tty"):
                return win
        return None

    win = find_win()
    if not win:
        return {"ok": True} if request.get("action") == "close" else {"error": "This Kitty window has closed."}

    action = request.get("action")
    if action == "read":
        screen = kitty_screen(sock, win_id, win["rows"])
        if screen is None:
            return {"error": "This Kitty window has closed."}
        info = {"pane": request["pane"], "screen": screen, "terminal": "Kitty", "inputMode": "raw"}
        if win["cols"] > 0:
            info["cols"] = win["cols"]
        if win["rows"] > 0:
            info["rows"] = win["rows"]
        if request.get("needTheme"):
            theme = kitty_theme(sock, win_id)
            if theme:
                info["theme"] = theme
        return info

    if action == "focus":
        kitty_run(sock, ["focus-window", "--match", f"id:{win_id}"])
        activate_app("kitty")
        return {"ok": True}

    if action == "close":
        kitty_run(sock, ["close-window", "--match", f"id:{win_id}"])
        return {"ok": True}

    def read_now():
        current = find_win()
        if not current:
            return None
        screen = kitty_screen(sock, win_id, current["rows"])
        if screen is None:
            return None
        return {"screen": screen, "cols": current["cols"], "rows": current["rows"]}

    return perform_raw("Kitty", read_now, lambda text: kitty_write(sock, win_id, text),
                       lambda: find_win() is not None, request)


def kitty_launch(command):
    sockets = kitty_sockets()
    if not sockets or not kitty_bin():
        return {"error": "Kitty remote control is unavailable."}
    sock = next(iter(sockets.values()))
    res = kitty_run(sock, ["launch", "--type=tab"])
    if not res or res.returncode != 0 or not res.stdout.strip().isdigit():
        return {"error": "Could not open a new Kitty tab."}
    win_id = int(res.stdout.strip())
    tty = ""
    for _ in range(15):
        for win in kitty_windows(sock):
            if win["id"] == win_id and TTY_RE.fullmatch(win["tty"]):
                tty = win["tty"]
                break
        if tty:
            break
        time.sleep(0.1)
    if not tty:
        return {"error": "Could not identify the new Kitty window."}
    if not kitty_write(sock, win_id, command + "\r"):
        return {"error": "Could not start the session in Kitty."}
    return {"tty": tty, "terminal": "Kitty"}


# --- Windows Console & Windows Terminal ---

def wincon_run(request, timeout=8):
    if not IS_WIN:
        return {"error": "Windows console bridge is only available on Windows."}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        output = subprocess.run([sys.executable, str(ROOT / "wincon.py")],
                                input=json.dumps(request), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                creationflags=flags)
        if output.returncode == 0 and output.stdout.strip():
            return json.loads(output.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return {"error": "Cannot reach Windows console."}


def wincon_scan(ttys):
    want = [t for t in ttys if WINCON_TTY_RE.fullmatch(t)]
    if not want:
        return {}
    res = wincon_run({"action": "scan", "ttys": want})
    return res.get("terminals") or {}


def wincon_action(request):
    pane = request.get("pane") or ""
    tty = request.get("tty") or ""
    m = WINCON_TTY_RE.fullmatch(tty)
    if not m or pane != f"wincon:{m[2]}":
        return {"ok": True} if request.get("action") == "close" else {"error": "This console has closed."}
    return wincon_run(request)


def wt_bin():
    if not IS_WIN:
        return ""
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WindowsApps/wt.exe"
    return find_bin("wt", (str(local),))


def _win_shell():
    return find_bin("pwsh") or find_bin("powershell") or find_bin("cmd")


def _ps_quote(value):
    return "'" + value.replace("'", "''") + "'"


def _win_shell_args(shell, command, argv=None):
    base = os.path.basename(shell).lower()
    if base in ("pwsh.exe", "powershell.exe", "pwsh", "powershell"):
        run = ("& " + " ".join(_ps_quote(a) for a in argv)) if argv else command
        return [shell, "-NoExit", "-Command", run]
    run = subprocess.list2cmdline(argv) if argv else command
    return [shell, "/k", run]


def wt_launch(command, cwd=None, argv=None):
    wt = wt_bin()
    if not wt:
        return {"error": "Windows Terminal is not installed."}
    shell = _win_shell()
    if not shell:
        return {"error": "No Windows shell found."}
    cmd = [wt, "-w", "0", "new-tab"]
    if cwd:
        cmd += ["-d", cwd]
    cmd += ["--", *_win_shell_args(shell, command, argv=argv)]
    try:
        subprocess.Popen(cmd, **_subproc_kwargs())
    except OSError:
        return {"error": "Could not open a new Windows Terminal tab."}
    return {"tty": "", "terminal": "Windows Terminal"}


def console_launch(command, cwd=None, argv=None):
    shell = _win_shell()
    if not shell:
        return {"error": "No Windows shell found."}
    cmd = _win_shell_args(shell, command, argv=argv)
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    try:
        subprocess.Popen(cmd, cwd=cwd or None, creationflags=flags)
    except OSError:
        return {"error": "Could not open a new Console window."}
    return {"tty": "", "terminal": "Console"}


# --- Linux Desktop Terminal fallback (launch only) ---

LINUX_DESKTOP_TERMS = (
    ("ghostty", "Ghostty", lambda b, sh, c: [b, "-e", sh, "-lc", c]),
    ("alacritty", "Alacritty", lambda b, sh, c: [b, "-e", sh, "-lc", c]),
    ("gnome-terminal", "GNOME Terminal", lambda b, sh, c: [b, "--", sh, "-lc", c]),
    ("konsole", "Konsole", lambda b, sh, c: [b, "-e", sh, "-lc", c]),
    ("xfce4-terminal", "XFCE Terminal", lambda b, sh, c: [b, "-x", sh, "-lc", c]),
    ("foot", "Foot", lambda b, sh, c: [b, sh, "-lc", c]),
    ("x-terminal-emulator", "Terminal", lambda b, sh, c: [b, "-e", sh, "-lc", c]),
    ("xterm", "XTerm", lambda b, sh, c: [b, "-e", sh, "-lc", c]),
)


def linux_desktop_terminal():
    if not IS_LINUX:
        return None
    for name, label, builder in LINUX_DESKTOP_TERMS:
        binary = find_bin(name)
        if binary:
            return binary, label, builder
    return None


def desktop_launch(command):
    found = linux_desktop_terminal()
    if not found:
        return {"error": "No supported terminal emulator found. Start tmux, WezTerm or Kitty."}
    binary, label, builder = found
    shell = os.environ.get("SHELL") or "/bin/sh"
    if not os.path.isfile(shell) or not os.access(shell, os.X_OK):
        shell = "/bin/sh"
    script = f"{command}; exec {shlex.quote(shell)}"
    try:
        subprocess.Popen(builder(binary, shell, script), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return {"error": f"Could not open {label}."}
    return {"tty": "", "terminal": label}


# --- Unified routing & discovery ---

def focus_host_tty(tty):
    if IS_MAC:
        res = jxa({"action": "focus_tty", "tty": tty}, timeout=3)
        if res.get("ok"):
            return True
    if wezterm_bin():
        for sock in wezterm_sockets().values():
            for pane in wezterm_list(sock):
                if _wezterm_pane_tty(pane) == tty and isinstance(pane.get("pane_id"), int):
                    wezterm_run(sock, ["activate-pane", "--pane-id", str(pane["pane_id"])])
                    activate_app("WezTerm")
                    return True
    if kitty_bin():
        for sock in kitty_sockets().values():
            for win in kitty_windows(sock):
                if win["tty"] == tty:
                    kitty_run(sock, ["focus-window", "--match", f"id:{win['id']}"])
                    activate_app("kitty")
                    return True
    return False


def available():
    """Return available launch targets, preferring currently running terminals."""
    targets = []
    if IS_MAC:
        status = jxa({"action": "status"}, timeout=3)
        iterm_running = bool(status.get("iterm"))
        terminal_running = bool(status.get("terminal"))
        iterm_installed = iterm_running or app_exists((
            "/Applications/iTerm.app",
            str(HOME / "Applications/iTerm.app"),
        ))
        terminal_installed = terminal_running or app_exists(("/System/Applications/Utilities/Terminal.app",))
        if iterm_installed:
            targets.append({"id": "iterm", "label": LABELS["iterm"], "running": iterm_running})
        if terminal_installed:
            targets.append({"id": "terminal", "label": LABELS["terminal"], "running": terminal_running})
    if not IS_WIN:
        if wezterm_bin() and wezterm_sockets():
            targets.append({"id": "wezterm", "label": LABELS["wezterm"], "running": True})
        if kitty_bin() and kitty_sockets():
            targets.append({"id": "kitty", "label": LABELS["kitty"], "running": True})
        if tmux_has_server() and tmux_panes():
            targets.append({"id": "tmux", "label": LABELS["tmux"], "running": True})
        if IS_LINUX:
            desktop = linux_desktop_terminal()
            if desktop:
                targets.append({"id": "desktop", "label": desktop[1], "running": False})
    else:
        if wezterm_bin() and wezterm_sockets():
            targets.append({"id": "wezterm", "label": LABELS["wezterm"], "running": True})
        if wt_bin():
            targets.append({"id": "wt", "label": LABELS["wt"], "running": True})
        targets.append({"id": "console", "label": LABELS["console"], "running": False})

    # Prefer a running terminal first so launching opens a tab in what the user is already using.
    targets.sort(key=lambda item: (not item["running"],))
    return targets


def default_launch_backend():
    targets = available()
    if targets:
        return targets[0]["id"]
    if IS_WIN:
        return "console"
    if IS_LINUX:
        return "desktop"
    return "terminal"


def scan_all(request):
    ttys = list(request.get("ttys") or [])
    if not ttys:
        return {"terminals": {}}
    terminals = {}
    jxa_error = None
    if IS_MAC:
        jxa_result = jxa(request)
        jxa_error = jxa_result.get("error")
        for tty, info in (jxa_result.get("terminals") or {}).items():
            terminals[tty] = info

    remaining = [t for t in ttys if t not in terminals]
    if remaining and not IS_WIN:
        for tty, info in tmux_scan(remaining).items():
            terminals.setdefault(tty, info)
        remaining = [t for t in ttys if t not in terminals]
    if remaining:
        for tty, info in wezterm_scan(remaining).items():
            terminals.setdefault(tty, info)
        remaining = [t for t in ttys if t not in terminals]
    if remaining and not IS_WIN:
        for tty, info in kitty_scan(remaining, request.get("cachedThemes") or (),
                                    bool(request.get("light"))).items():
            terminals.setdefault(tty, info)
        remaining = [t for t in ttys if t not in terminals]
    if remaining and IS_WIN:
        for tty, info in wincon_scan(remaining).items():
            terminals.setdefault(tty, info)
        remaining = [t for t in ttys if t not in terminals]

    out = {"terminals": terminals}
    if remaining and jxa_error:
        out["error"] = jxa_error
    return out


def dispatch(**request):
    action = request.get("action")
    if action == "scan":
        return scan_all(request)
    if action == "launch":
        target = request.get("terminal") or default_launch_backend()
        if target not in BACKENDS:
            return {"error": "Unsupported terminal."}
        command = request.get("command", "")
        cwd = request.get("cwd")
        argv = request.get("argv")
        if target == "terminal":
            return jxa({"action": "launch", "backend": "terminal", "command": command})
        if target == "iterm":
            return jxa({"action": "launch", "backend": "iterm", "command": command})
        if target == "tmux":
            return tmux_launch(command)
        if target == "wezterm":
            return wezterm_launch(command, cwd=cwd, argv=argv)
        if target == "kitty":
            return kitty_launch(command)
        if target == "wt":
            return wt_launch(command, cwd=cwd, argv=argv)
        if target == "console":
            return console_launch(command, cwd=cwd, argv=argv)
        if target == "desktop":
            return desktop_launch(command)

    pane = request.get("pane") or ""
    if isinstance(pane, str):
        if pane.startswith("tmux:"):
            return tmux_action(request)
        if pane.startswith("wezterm:"):
            return wezterm_action(request)
        if pane.startswith("kitty:"):
            return kitty_action(request)
        if pane.startswith("wincon:"):
            return wincon_action(request)
        if pane.startswith("terminal:"):
            return jxa(dict(request, backend="terminal"))
    if IS_MAC:
        return jxa(dict(request, backend="iterm"))
    return {"error": "Unsupported terminal pane."}
