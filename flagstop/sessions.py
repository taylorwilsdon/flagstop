"""Discover interactive agents and read recent messages from their local stores."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from contextlib import closing, suppress
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import usage
from .tool_use import ToolUse, valid

IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
IS_WIN = sys.platform == "win32"

HOME = Path.home()
CLAUDE = Path(os.getenv("CLAUDE_CONFIG_DIR", HOME / ".claude"))
CODEX = Path(os.getenv("CODEX_HOME", HOME / ".codex"))
AGY = HOME / ".gemini/antigravity-cli"
UUID = re.compile(r"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}")
TTY_RE = re.compile(r"^/dev/(?:ttys\d+|pts/\d+|tty\d+)$")
AGENT_CMDS = ("claude", "codex", "agy")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
READ_ERRORS = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError, AttributeError)


def _match_agent_cmd(name, args=()):
    """Identify a Claude Code, Codex or Antigravity process from its name or argv."""
    base = os.path.basename(name or "").lower()
    if base.endswith(".exe"):
        base = base[:-4]
    if base in AGENT_CMDS or VERSION_RE.fullmatch(base):
        return base
    if args:
        arg0 = os.path.basename(args[0]).lower()
        if arg0.endswith(".exe"):
            arg0 = arg0[:-4]
        if arg0 in AGENT_CMDS or VERSION_RE.fullmatch(arg0):
            return arg0
        if base in ("node", "nodejs", "bun") and len(args) > 1:
            script = args[1].replace("\\", "/").lower()
            sbase = os.path.basename(script)
            if sbase in AGENT_CMDS:
                return sbase
            if "/claude-code/" in script or "@anthropic-ai/claude-code" in script:
                return "claude"
            if "/@openai/codex/" in script or "/codex-cli/" in script:
                return "codex"
            if "/antigravity-cli/" in script:
                return "agy"
    return ""


def _record_open_path(proc, value):
    if value.endswith(".lock") and UUID.fullmatch(Path(value).stem):
        path = Path(value)
        if path.parent in (AGY / "presence", CODEX / "thread-writer-locks"):
            proc["locks"].append(path.stem)
    elif value.endswith(".jsonl"):
        path = Path(value)
        with suppress(ValueError):
            if path.is_relative_to(CODEX / "sessions") and UUID.fullmatch(path.stem[-36:]):
                proc["logs"][path.stem[-36:]] = path


def _lock_pid(path):
    with suppress(OSError, ValueError):
        raw = path.read_bytes()[:256].decode("utf-8", errors="ignore").strip()
        if not raw:
            return None
        if raw.isdigit():
            return int(raw)
        if raw.startswith("{"):
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("pid"), int) and not isinstance(data.get("pid"), bool):
                return data["pid"]
    return None


def processes_linux(proc_root=Path("/proc"), uid=None):
    """Discover live agent processes from Linux /proc without requiring lsof."""
    if uid is None:
        uid = os.getuid()
    found = []
    with suppress(OSError):
        entries = list(os.scandir(proc_root))
    if "entries" not in locals():
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pdir = Path(entry.path)
        try:
            if pdir.stat().st_uid != uid:
                continue
            comm = (pdir / "comm").read_text(errors="replace").strip()
        except OSError:
            continue
        args = ()
        cmd = _match_agent_cmd(comm)
        if not cmd:
            with suppress(OSError):
                raw = (pdir / "cmdline").read_bytes()
                args = tuple(part.decode(errors="replace") for part in raw.split(b"\x00") if part)
            cmd = _match_agent_cmd(comm, args)
        if not cmd:
            continue
        pid = int(entry.name)
        proc = dict(pid=pid, cmd=cmd, cwd="", tty="", logs={}, locks=[])
        with suppress(OSError):
            proc["cwd"] = os.readlink(pdir / "cwd")
        with suppress(OSError):
            fd0 = os.readlink(pdir / "fd" / "0")
            if TTY_RE.fullmatch(fd0):
                proc["tty"] = fd0
        with suppress(OSError):
            for fd in os.scandir(pdir / "fd"):
                with suppress(OSError):
                    _record_open_path(proc, os.readlink(fd.path))
        found.append(proc)
    return found


def _win_read_unicode_string(k32, handle, buf, offset, ptr_size):
    import ctypes
    length = int.from_bytes(buf[offset:offset + 2], "little")
    ptr_off = offset + (8 if ptr_size == 8 else 4)
    addr = int.from_bytes(buf[ptr_off:ptr_off + ptr_size], "little")
    if not length or not addr or length > 65536:
        return ""
    raw = ctypes.create_string_buffer(length)
    read = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(handle, ctypes.c_void_p(addr), raw, length, ctypes.byref(read)):
        return ""
    return raw.raw[:read.value].decode("utf-16-le", errors="replace").rstrip("\x00")


def _win_read_terminal_env(k32, handle, env_addr):
    """Extract only non-sensitive terminal identifiers from a process environment block."""
    import ctypes
    if not env_addr:
        return {}
    wanted = {}
    keys = ("WEZTERM_PANE", "WT_SESSION")
    chunks = bytearray()
    chunk_size = 4096
    max_bytes = 262144
    buf = ctypes.create_string_buffer(chunk_size)
    read = ctypes.c_size_t(0)
    offset = 0
    while offset < max_bytes:
        if not k32.ReadProcessMemory(handle, ctypes.c_void_p(env_addr + offset), buf, chunk_size, ctypes.byref(read)):
            break
        n = read.value
        if n < 2:
            break
        chunks.extend(buf.raw[:n])
        # Double NUL UTF-16LE marks end of environment block.
        if b"\x00\x00\x00\x00" in chunks[max(0, len(chunks) - n - 4):]:
            break
        offset += n
    if not chunks:
        return wanted
    text = bytes(chunks).decode("utf-16-le", errors="ignore")
    for entry in text.split("\x00"):
        if not entry:
            break
        k, sep, v = entry.partition("=")
        if sep:
            ku = k.upper()
            if ku in keys and v:
                wanted[ku] = v
                if len(wanted) == len(keys):
                    break
    return wanted


def _win_peb_info(pid):
    """Read CWD, command line, console flag and terminal env vars from a Windows process PEB."""
    import ctypes
    from ctypes import wintypes
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    ptr_size = ctypes.sizeof(ctypes.c_void_p)

    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.ReadProcessMemory.restype = wintypes.BOOL
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p,
                                                ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long

    handle = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return None
    try:
        pbi = ctypes.create_string_buffer(ptr_size * 6)
        ret_len = ctypes.c_ulong(0)
        if ntdll.NtQueryInformationProcess(handle, 0, pbi, len(pbi), ctypes.byref(ret_len)) != 0:
            return None
        peb_addr = int.from_bytes(pbi.raw[ptr_size:ptr_size * 2], "little")
        if not peb_addr:
            return None
        peb_off = 0x20 if ptr_size == 8 else 0x10
        pp_ptr_buf = ctypes.create_string_buffer(ptr_size)
        read = ctypes.c_size_t(0)
        if not k32.ReadProcessMemory(handle, ctypes.c_void_p(peb_addr + peb_off),
                                     pp_ptr_buf, ptr_size, ctypes.byref(read)):
            return None
        pp_addr = int.from_bytes(pp_ptr_buf.raw, "little")
        if not pp_addr:
            return None
        pp_size = 0x90 if ptr_size == 8 else 0x50
        pp_buf = ctypes.create_string_buffer(pp_size)
        if not k32.ReadProcessMemory(handle, ctypes.c_void_p(pp_addr), pp_buf, pp_size, ctypes.byref(read)):
            return None
        raw = pp_buf.raw
        console_handle = int.from_bytes(raw[0x10:0x10 + ptr_size], "little")
        invalid_handles = {0, (1 << (ptr_size * 8)) - 1, (1 << (ptr_size * 8)) - 2, (1 << (ptr_size * 8)) - 3}
        has_console = console_handle not in invalid_handles
        cwd_off = 0x38 if ptr_size == 8 else 0x24
        cmd_off = 0x70 if ptr_size == 8 else 0x40
        env_off = 0x80 if ptr_size == 8 else 0x48
        cwd = _win_read_unicode_string(k32, handle, raw, cwd_off, ptr_size)
        if len(cwd) > 3 and cwd.endswith(("\\", "/")):
            cwd = cwd.rstrip("\\/")
        cmdline = _win_read_unicode_string(k32, handle, raw, cmd_off, ptr_size)
        env_addr = int.from_bytes(raw[env_off:env_off + ptr_size], "little")
        env = _win_read_terminal_env(k32, handle, env_addr)
        return dict(cwd=cwd, cmdline=cmdline, has_console=has_console, env=env)
    finally:
        k32.CloseHandle(handle)


def _win_snapshot_processes():
    """Return [(pid, ppid, exe_name)] via Win32 Toolhelp32 snapshot."""
    import ctypes
    from ctypes import wintypes
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []
    out = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                out.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    return out


def _win_split_cmdline(cmdline):
    if not cmdline:
        return ()
    parts, cur, in_quote = [], [], False
    for ch in cmdline:
        if ch == '"':
            in_quote = not in_quote
        elif ch.isspace() and not in_quote:
            if cur:
                parts.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return tuple(parts)


def processes_windows():
    """Discover live agent processes on Windows using Win32 APIs and agent session records."""
    snap = _win_snapshot_processes()
    claude_pids = set()
    with suppress(OSError):
        for path in (CLAUDE / "sessions").glob("*.json"):
            if path.stem.isdigit():
                claude_pids.add(int(path.stem))

    pid_locks = defaultdict(list)
    for folder in (AGY / "presence", CODEX / "thread-writer-locks"):
        with suppress(OSError):
            for lock in folder.glob("*.lock"):
                if UUID.fullmatch(lock.stem):
                    owner = _lock_pid(lock)
                    if owner:
                        pid_locks[owner].append(lock.stem)

    found = []
    for pid, _ppid, exe_name in snap:
        if pid <= 4:
            continue
        cmd = _match_agent_cmd(exe_name)
        is_node = exe_name.lower() in ("node.exe", "bun.exe")
        if not cmd and not is_node and pid not in claude_pids:
            continue
        info = _win_peb_info(pid)
        if info is None:
            if pid not in claude_pids:
                continue
            info = dict(cwd="", cmdline="", has_console=True, env={})
        args = _win_split_cmdline(info["cmdline"])
        if not cmd:
            cmd = _match_agent_cmd(exe_name, args) or ("claude" if pid in claude_pids else "")
        if not cmd:
            continue
        lower_args = {a.lower() for a in args[1:]}
        is_daemon = (cmd == "codex" and bool(lower_args & {"app-server", "mcp-server"}))
        env = info["env"]
        wez_pane = env.get("WEZTERM_PANE", "")
        wt_session = env.get("WT_SESSION", "")
        tty = ""
        if not is_daemon:
            if wez_pane.isdigit():
                tty = f"wezterm:{wez_pane}"
            elif wt_session:
                tty = f"wt:{pid}"
            elif info["has_console"]:
                tty = f"wincon:{pid}"
        found.append(dict(
            pid=pid,
            cmd=cmd,
            cwd=info["cwd"],
            tty=tty,
            logs={},
            locks=list(pid_locks.get(pid, ())),
        ))
    return found


def processes():
    if IS_LINUX:
        return processes_linux()
    if IS_WIN:
        return processes_windows()
    # Claude's native binary often has just a version number as its process name.
    cmd = ["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), "-c", "codex",
           "-c", "claude", "-c", "agy", "-c", r"/^[0-9]+\.[0-9]+\.[0-9]+$/", "-Fpcfn"]
    result = subprocess.run(cmd, capture_output=True, timeout=5)
    if result.returncode and result.stderr and not result.stdout:
        raise RuntimeError("Could not inspect local processes with lsof.")
    return parse_processes(result.stdout.decode(errors="replace").splitlines())


def parse_processes(lines):
    found = []
    for line in lines:
        field, value = line[:1], line[1:]
        if field == "p":
            proc = dict(pid=int(value), cwd="", tty="", logs={}, locks=[])
            found.append(proc)
            fd = ""
        elif field == "c":
            proc["cmd"] = value
        elif field == "f":
            fd = value
        elif field == "n":
            if fd == "cwd":
                proc["cwd"] = value
            elif fd == "0" and TTY_RE.fullmatch(value):
                proc["tty"] = value
            else:
                _record_open_path(proc, value)
    return found


def database(path):
    uri = path.as_uri() + "?mode=ro"
    if not Path(str(path) + "-wal").exists():
        uri += "&immutable=1"
    return closing(sqlite3.connect(uri, uri=True, timeout=0.08))


def timestamp(value):
    if not value:
        return 0
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def message(role, body, at=None):
    return {"role": role, "text": body.strip()[:32000], "time": timestamp(at)}


LOG_LIMIT = 4 * 1024 * 1024


def json_lines(path, limit=None):
    # A large tool result can dwarf the entire conversation. Bound work per refresh.
    with path.open("rb") as f:
        start = max(0, f.seek(0, 2) - (limit or LOG_LIMIT))
        f.seek(start)
        if start:
            f.readline()
        for line in f:
            if len(line) < 1000000:
                with suppress(ValueError, RecursionError):
                    record = json.loads(line)
                    if isinstance(record, dict):
                        yield record


@lru_cache(maxsize=40)
def transcript(path, modified, agent):
    messages, model, state, activity = [], "", "unknown", ""
    counts, plan = {}, {}
    tools = ToolUse()
    claude_usage = usage.ClaudeUsage()
    for record in json_lines(path):
        at = record.get("timestamp")
        tools.history.time = 0
        with suppress(*READ_ERRORS, OverflowError):
            tools.history.time = timestamp(at)
        if agent == "claude":
            role = record.get("type")
            if record.get("isMeta") or record.get("isSidechain"):
                continue
            same_session = record.get("sessionId", path.stem) == path.stem
            if same_session:
                claude_usage.add(record)
            if role not in ("assistant", "user"):
                continue
            payload = record.get("message", {})
            if not isinstance(payload, dict):
                continue
            if role == "assistant" and payload.get("model") not in (None, "<synthetic>"):
                model = payload["model"]
            parts = payload.get("content", "")
            if isinstance(parts, str):
                parts = [{"type": "text", "text": parts}]
            if not isinstance(parts, list):
                continue
            for part in parts:
                if not isinstance(part, dict):
                    continue
                tools.history.position = len(messages)
                if (part.get("type") in ("tool_use", "server_tool_use") and role == "assistant"
                        and same_session and payload.get("model") != "<synthetic>"):
                    activity = part["name"] if isinstance(part.get("name"), str) else ""
                    tools.call(activity, part.get("input"), key=part.get("id"))
                    tools.plugin(part)
                if same_session and part.get("tool_use_id") and str(part.get("type")).endswith("tool_result"):
                    tools.claude_result(part, record.get("toolUseResult") if len(parts) == 1 else None)
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    body = part["text"]
                    if role == "user" and same_session:
                        tools.claude_command(body)
                    if not body.startswith(("<system-reminder", "<local-command-", "<command-name",
                                            "<task-notification", "<teammate-message")):
                        messages.append(message(role, body, at))
                        activity = ""
        else:
            payload = record.get("payload", {})
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type")
            same_session = payload.get("thread_id", path.stem[-36:]) == path.stem[-36:]
            if same_session:
                tools.history.position = len(messages)
                tools.codex(record.get("type"), payload)
            if record.get("type") == "turn_context":
                model = payload.get("model", model)
            if record.get("type") == "token_usage_record" and same_session:
                counts = usage.codex_tokens(payload.get("thread_token_usage")) or counts
            if record.get("type") != "event_msg":
                continue
            if kind == "token_count" and same_session:
                info = payload.get("info")
                if isinstance(info, dict):
                    counts = usage.codex_tokens(info.get("total_token_usage")) or counts
                snapshot = usage.codex_plan(payload.get("rate_limits"))
                if snapshot:
                    plan = snapshot
                    if at:
                        with suppress(*READ_ERRORS, OverflowError):
                            plan["asOf"] = timestamp(at)
            elif kind in ("task_started", "turn_started"):
                state, activity = "working", ""
            elif kind in ("task_complete", "turn_complete", "turn_aborted", "task_aborted"):
                state, activity = "idle", ""
            elif kind in ("agent_message", "user_message"):
                role = "user" if kind == "user_message" else "assistant"
                messages.append(message(role, payload["message"], at))
            elif kind == "item_completed":
                item = payload.get("item", {})
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type in ("UserMessage", "AgentMessage"):
                    if not isinstance(item.get("content"), list):
                        continue
                    text = "\n".join(p["text"] for p in item["content"]
                                     if isinstance(p, dict) and isinstance(p.get("text"), str))
                    role = "user" if item_type == "UserMessage" else "assistant"
                    if text and (not messages or messages[-1]["text"] != text.strip()):
                        messages.append(message(role, text, at))
                    activity = ""
                elif item_type == "CommandExecution":
                    activity = "Running commands"
                elif item_type == "FileChange":
                    activity = "Editing files"
    if agent == "claude":
        counts = claude_usage.totals()
        if counts:
            partial = not claude_usage.snapshot and path.stat().st_size > LOG_LIMIT
            counts["source"] = "recent" if partial else "claude"
    return tools.history.merge(messages), model, state, activity, {**counts, **plan}, claude_usage.owner, tools.summary()


def read_log(session, path):
    session["_log"] = path
    modified = path.stat().st_mtime_ns
    messages, model, state, activity, totals, owner, tools = transcript(path, modified, session["agent"])
    session.update(messages=messages, model=model, activity=activity, usage=totals.copy(), toolUse=tools)
    if owner:
        config = CLAUDE / ".claude.json" if "CLAUDE_CONFIG_DIR" in os.environ else HOME / ".claude.json"
        session["usage"].update(usage.claude_plan(config, owner))
    if session["agent"] == "codex":
        session.update(status=state, updated=modified // 1000000)


def claude(session):
    info = json.loads((CLAUDE / f"sessions/{session['pid']}.json").read_bytes())
    if info.get("pid") != session["pid"] or info.get("kind") != "interactive":
        return
    sid = info["sessionId"]
    if not UUID.fullmatch(sid):
        return
    state = {"busy": "working", "idle": "idle", "waiting": "waiting", "shell": "shell",
             "needs_input": "waiting", "permission": "waiting"}.get(info.get("status"), "unknown")
    session.update(agent="claude", sid=sid, title=info.get("name"), status=state,
                   updated=info.get("updatedAt", 0), cwd=info["cwd"])
    project = re.sub(r"[^a-zA-Z0-9]", "-", info["cwd"])
    path = CLAUDE / "projects" / project / (sid + ".jsonl")
    if not path.exists():
        path = next((CLAUDE / "projects").glob(f"*/{sid}.jsonl"), path)
    read_log(session, path)


@lru_cache(maxsize=64)
def codex_workspace(path):
    with path.open("rb") as f:
        meta = json.loads(f.readline(LOG_LIMIT)).get("payload", {})
    if (meta.get("thread_source", "user") == "user" and not isinstance(meta.get("source"), dict)
            and meta.get("originator") in (None, "codex-tui", "codex_cli_rs")):
        return meta.get("cwd")


def codex_logs(proc):
    logs = dict(proc["logs"])
    # An idle thread can release its rollout file but retain the writer lock.
    missing = set(proc["locks"]) - logs.keys()
    if missing:
        with suppress(*READ_ERRORS), database(CODEX / "state_5.sqlite") as db:
            for sid in missing:
                row = db.execute("SELECT rollout_path FROM threads WHERE id=?", (sid,)).fetchone()
                if row and Path(row[0]).is_relative_to(CODEX / "sessions"):
                    logs[sid] = Path(row[0])
    return logs


def _codex_starts_linux(pids, proc_root=Path("/proc")):
    starts = {}
    btime = None
    with suppress(OSError):
        for line in (proc_root / "stat").read_text(errors="replace").splitlines():
            if line.startswith("btime "):
                btime = int(line.split()[1])
                break
    if btime is None:
        return starts
    ticks = os.sysconf("SC_CLK_TCK")
    for pid in pids:
        with suppress(OSError, ValueError, IndexError):
            stat_text = (proc_root / str(pid) / "stat").read_text(errors="replace")
            fields = stat_text[stat_text.rindex(")") + 2:].split()
            starts[int(pid)] = btime + int(int(fields[19]) / ticks)
    return starts


def _codex_starts_windows(pids):
    import ctypes
    from ctypes import wintypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                    ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                                    ctypes.POINTER(wintypes.FILETIME)]
    k32.GetProcessTimes.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    starts = {}
    for pid in pids:
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            continue
        try:
            created, exit_t, kernel_t, user_t = (wintypes.FILETIME() for _ in range(4))
            if k32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exit_t),
                                   ctypes.byref(kernel_t), ctypes.byref(user_t)):
                ft = (created.dwHighDateTime << 32) | created.dwLowDateTime
                unix_ts = (ft - 116444736000000000) // 10000000
                if unix_ts > 0:
                    starts[int(pid)] = unix_ts
        finally:
            k32.CloseHandle(handle)
    return starts


def codex_starts(pids):
    # Exclude records from earlier processes that used the same PID.
    if IS_LINUX:
        return _codex_starts_linux(pids)
    if IS_WIN:
        return _codex_starts_windows(pids)
    result = subprocess.run(["/bin/ps", "-p", ",".join(map(str, pids)), "-o", "pid=,lstart="],
                            env={"LC_ALL": "C"}, capture_output=True, text=True, timeout=2)
    starts = {}
    for line in result.stdout.splitlines():
        with suppress(ValueError):
            pid, date = line.strip().split(None, 1)
            starts[int(pid)] = int(datetime.strptime(date, "%a %b %d %H:%M:%S %Y").timestamp())
    return starts


STREAM_SUFFIX = 80


def codex_stream(db, pid, started):
    # The daemon writes rollouts, but the TUI logs the Markdown deltas it displays.
    # Require the partial index so a schema change cannot trigger a full log scan.
    rows = db.execute("""
        SELECT process_uuid, ts, target,
               CASE WHEN target='codex_tui::markdown_stream' THEN substr(feedback_log_body,1,1024) END
        FROM logs INDEXED BY idx_logs_process_uuid_threadless_ts
        WHERE thread_id IS NULL AND process_uuid GLOB ? AND ts >= ?
        ORDER BY process_uuid, ts DESC, ts_nanos DESC, id DESC LIMIT 128
    """, (f"pid:{pid}:*", started))
    text, latest, process = "", None, None
    for key, ts, target, body in rows:
        if process and key != process:
            return
        process = key
        if target != "codex_tui::markdown_stream":
            continue
        if not body or not body.startswith("push_delta: "):
            return
        latest = latest or ts
        text = json.loads(body[len("push_delta: "):]) + text
        if len(text.rstrip()) >= STREAM_SUFFIX:
            return latest, text.rstrip()[-STREAM_SUFFIX:]


def codex_shared(pids, candidates):
    if len(pids) == len(candidates) == 1:
        return {pids[0]: next(iter(candidates.items()))}
    # Only pair a terminal and a live thread if the latest reply agrees in both
    # content and time, and neither side has a second possible match.
    replies = defaultdict(list)
    for sid, path in candidates.items():
        with suppress(*READ_ERRORS):
            messages = transcript(path, path.stat().st_mtime_ns, "codex")[0]
            last = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
            if last and last["time"] and len(last["text"]) >= STREAM_SUFFIX:
                replies[last["text"][-STREAM_SUFFIX:]].append((sid, last["time"] // 1000))
    if not replies:
        return {}
    matches = defaultdict(list)
    with suppress(*READ_ERRORS, subprocess.SubprocessError), database(CODEX / "logs_2.sqlite") as db:
        starts = codex_starts(pids)
        if starts.keys() != set(pids):
            return {}
        for pid, started in starts.items():
            stream = codex_stream(db, pid, started)
            if not stream:
                continue
            latest, suffix = stream
            if len(replies[suffix]) == 1:
                sid, ts = replies[suffix][0]
                if abs(ts - latest) <= 5:
                    matches[sid].append(pid)
        return {owners[0]: (sid, candidates[sid]) for sid, owners in matches.items() if len(owners) == 1}
    return {}


def _norm_cwd(path):
    if not path:
        return ""
    norm = os.path.normpath(path)
    return os.path.normcase(norm) if IS_WIN else norm


def codex_matches(procs):
    direct, terminals, shared = {}, defaultdict(list), defaultdict(dict)
    for proc in procs:
        if proc.get("cmd") != "codex":
            continue
        logs = codex_logs(proc)
        if proc["tty"]:
            if len(logs) == 1:
                direct[proc["pid"]] = next(iter(logs.items()))
            elif not logs:
                terminals[_norm_cwd(proc["cwd"])].append(proc["pid"])
        else:
            for sid, path in logs.items():
                with suppress(*READ_ERRORS):
                    cwd = codex_workspace(path)
                    if cwd:
                        shared[_norm_cwd(cwd)][sid] = path
    # On Windows, open FDs aren't exposed via /proc, so inspect active writer locks.
    if IS_WIN and terminals:
        lock_sids = []
        with suppress(OSError):
            for lock in (CODEX / "thread-writer-locks").glob("*.lock"):
                if UUID.fullmatch(lock.stem):
                    lock_sids.append(lock.stem)
        if lock_sids:
            with suppress(*READ_ERRORS), database(CODEX / "state_5.sqlite") as db:
                for sid in lock_sids:
                    row = db.execute("SELECT rollout_path FROM threads WHERE id=?", (sid,)).fetchone()
                    if row and Path(row[0]).is_relative_to(CODEX / "sessions"):
                        path = Path(row[0])
                        with suppress(*READ_ERRORS):
                            cwd = codex_workspace(path)
                            if cwd:
                                shared[_norm_cwd(cwd)].setdefault(sid, path)
    owned = {sid for sid, path in direct.values()}
    for cwd, pids in terminals.items():
        candidates = {sid: path for sid, path in shared[cwd].items() if sid not in owned}
        if candidates:
            direct.update(codex_shared(pids, candidates))
    return direct


def codex(session, sid, path):
    session["sid"] = sid
    with suppress(*READ_ERRORS):
        read_log(session, path)
    with database(CODEX / "state_5.sqlite") as db:
        row = db.execute("SELECT name, title FROM threads WHERE id=?", (sid,)).fetchone()
        if row:
            session["title"] = row[0] or row[1]
            totals = session.setdefault("usage", {})
            if "total" not in totals:
                value = db.execute("SELECT tokens_used FROM threads WHERE id=?", (sid,)).fetchone()
                if value and usage.count(value[0]) and value[0]:
                    totals["total"] = value[0]


def protobuf_fields(data):
    """Yield agy length-delimited fields and integers, skipping fixed-width fields."""
    pos = 0

    def varint():
        nonlocal pos
        value = 0
        for shift in range(0, 70, 7):
            byte = data[pos]
            pos += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError("Invalid varint")

    while pos < len(data):
        key = varint()
        wire = key & 7
        if wire == 2:
            size = varint()
            if pos + size > len(data):
                raise ValueError("Incomplete protobuf field")
            yield key >> 3, data[pos:pos + size]
            pos += size
        elif wire == 0:
            yield key >> 3, varint()
        elif wire in (1, 5):
            pos += 8 if wire == 1 else 4
        else:
            break


def protobuf_field(data, number):
    return next((value for key, value in protobuf_fields(data)
                 if key == number and isinstance(value, bytes)), b"")


def agy_generation(data):
    """Return a model request's chat metadata, model label and token counts."""
    # CortexStepGeneratorMetadata.chat_model (1) contains ModelUsageStats (4).
    chat = protobuf_field(data, 1)
    label = protobuf_field(chat, 21) or protobuf_field(chat, 19)
    model = label.decode(errors="replace") if 0 < len(label) <= 100 else ""
    stats = dict(protobuf_fields(protobuf_field(chat, 4)))
    # Output already includes thinking. Cache writes and reads are separate.
    if any(k in stats for k in (2, 3, 4, 5)):
        return chat, model, usage.tokens(*(stats.get(k, 0) for k in (2, 3, 5, 4)))
    return chat, model, {}


def agy_usage(db):
    entries, model, partial = [], "", False
    budget = LOG_LIMIT
    rows = db.execute("""SELECT CASE WHEN length(data)<2000000 THEN data END
                         FROM gen_metadata ORDER BY idx DESC LIMIT 257""")
    for index, (data,) in enumerate(rows):
        if index == 256 or (data and len(data) > budget):
            partial = True
            break
        if not data:
            partial = True
            continue
        budget -= len(data)
        with suppress(*READ_ERRORS):
            _, label, counts = agy_generation(data)
            model = model or label
            entries.append(counts)
    totals = usage.combine(entries)
    if totals:
        totals["source"] = "recent" if partial else "agy"
    return totals, model


def agy_tool_steps(db, tools):
    # CortexStepMetadata.tool_call links execution steps to the planner's calls.
    # Older databases may only have the typed payload. Keep both reads bounded.
    columns = {row[1] for row in db.execute("PRAGMA table_info(steps)")}
    status = "status" if "status" in columns else "NULL"
    meta = "CASE WHEN length(metadata)<=16384 THEN metadata END" if "metadata" in columns else "NULL"
    rows = db.execute(f"""SELECT idx,step_type,{status},{meta},
        CASE WHEN step_type IN (8,21,38) AND length(step_payload)<=65536 THEN step_payload END
        FROM steps WHERE idx > (SELECT max(idx) FROM steps)-256
        AND step_type NOT IN (14,15) ORDER BY idx DESC LIMIT 128""")
    states = {1: "pending", 2: "running", 3: "done", 4: "error", 6: "cancelled", 7: "error",
              9: "pending", 11: "queued", 12: "interrupted"}
    budget = LOG_LIMIT
    for idx, kind, status, metadata, data in rows:
        budget -= len(metadata or b"") + len(data or b"")
        if budget < 0:
            break
        with suppress(*READ_ERRORS):
            tools.history.position = idx
            call = protobuf_field(metadata or b"", 4)
            result = {"status": states[status]} if status in states else {}
            args = None
            detail = ""
            if data and kind == 38:
                step = protobuf_field(data, 47)
                server = protobuf_field(step, 1).decode()
                if valid(server):
                    tools.server(server)
                    detail = server
                call = call or protobuf_field(step, 2)
                if dict(protobuf_fields(step)).get(7):
                    result["status"] = "rejected"
                elif protobuf_field(step, 3):
                    result["returned"] = True
            elif data and kind == 8:
                step = protobuf_field(data, 14)
                skill = protobuf_field(protobuf_field(step, 18), 1).decode()
                path = protobuf_field(step, 1).decode()
                skill = tools.skill(skill, path)
                if skill:
                    detail = skill + "/SKILL.md"
                args = {"TargetFile": path}
            elif data and kind == 21:
                step = dict(protobuf_fields(protobuf_field(data, 28)))
                args = {"CommandLine": step.get(23, b"").decode()}
                if step.get(14):
                    result["status"] = "rejected"
                elif step.get(37):
                    result["status"] = "error"
                elif 6 in step:
                    result["exit_code"] = step[6]
            name = protobuf_field(call, 2).decode()
            if not name and data and kind in (8, 21) and (detail or any(args.values())):
                name = "view_file" if kind == 8 else "run_command"
            if name:
                tools.call(name, args or protobuf_field(call, 3).decode(),
                           key=protobuf_field(call, 1).decode(), result=result or None, detail=detail)


@lru_cache(maxsize=16)
def agy_messages(path, revision):
    messages, positions = [], []
    tools = ToolUse(newest_first=True)
    totals, model = {}, ""
    with database(path) as db:
        rows = db.execute("""SELECT idx,step_type,step_payload FROM steps
            WHERE step_type IN (14,15) AND length(step_payload)<2000000
            ORDER BY idx DESC LIMIT 120""")
        for idx, kind, data in rows:
            # Only the user's display text and the assistant's public response.
            outer, inner = (19, 2) if kind == 14 else (20, 1)
            with suppress(*READ_ERRORS):
                step = protobuf_field(data, outer)
                text = protobuf_field(step, inner).decode()
                if text.strip():
                    messages.append(message("user" if kind == 14 else "assistant", text))
                    positions.append(idx)
                if kind == 15:
                    tools.history.position = idx
                    # PlannerResponse.tool_calls (7) contains ChatToolCall.name (2).
                    for field, call in protobuf_fields(step):
                        if field == 7 and isinstance(call, bytes):
                            tools.call(protobuf_field(call, 2).decode(), protobuf_field(call, 3).decode(),
                                       key=protobuf_field(call, 1).decode())
        with suppress(*READ_ERRORS):
            agy_tool_steps(db, tools)
        with suppress(*READ_ERRORS):
            totals, model = agy_usage(db)
    return tools.history.merge(messages[::-1], positions[::-1]), totals, model, tools.summary()


def agy(session, proc, agy_count=0):
    locks = proc["locks"]
    if not locks and IS_WIN and agy_count == 1:
        with suppress(OSError):
            locks = [p.stem for p in (AGY / "presence").glob("*.lock") if UUID.fullmatch(p.stem)]
    if len(locks) != 1:
        return
    sid = session["sid"] = locks[0]
    with database(AGY / "conversation_summaries.db") as db:
        row = db.execute("""SELECT title,status,last_modified_time FROM conversation_summaries
                            WHERE conversation_id=?""", (sid,)).fetchone()
        if row:
            state = {"IDLE": "idle", "RUNNING": "working", "WAITING": "waiting"}
            session.update(title=row[0], status=state.get(row[1].split("_")[-1], "unknown"),
                           updated=timestamp(row[2]))
    path = AGY / f"conversations/{sid}.db"
    messages, totals, model, tools = agy_messages(path, session["updated"])
    session.update(messages=messages, usage=totals.copy(), model=model, toolUse=tools)


def discover():
    procs = processes()
    matches = codex_matches(procs)
    agy_count = sum(1 for p in procs if p.get("cmd") == "agy" and p.get("tty"))
    plans = usage.local_plans()
    sessions = []
    for proc in procs:
        if not proc["tty"]:
            continue
        session = dict(pid=proc["pid"], tty=proc["tty"], cwd=proc["cwd"], sid="", status="unknown",
                       updated=0, activity="", messages=[], model="", title="", toolUse={})
        with suppress(*READ_ERRORS):
            if proc["cmd"] == "codex":
                session["agent"] = "codex"
                if proc["pid"] in matches:
                    codex(session, *matches[proc["pid"]])
            elif proc["cmd"] == "agy":
                session["agent"] = "agy"
                agy(session, proc, agy_count=agy_count)
            elif proc["cmd"] == "claude" or VERSION_RE.fullmatch(proc["cmd"]):
                if proc["cmd"] == "claude":
                    session["agent"] = "claude"
                claude(session)
        if "agent" not in session:
            continue
        usage.finish(session, plans)
        session["id"] = f"{session['agent']}-{session['pid']}-{session['sid']}"
        title = session["title"] or next((m["text"] for m in session["messages"]
                                          if m["role"] == "user"), "")
        session["title"] = " ".join(title.split())[:100] or Path(session["cwd"]).name or "New session"
        sessions.append(session)
    return sessions
