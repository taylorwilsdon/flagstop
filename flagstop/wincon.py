"""Windows Console / Windows Terminal bridge using Win32 Console APIs.

Invoked as a short-lived detached helper process with JSON on stdin so
AttachConsole(pid) never disturbs the Flagstop server's own console.
"""
from __future__ import annotations

import ctypes
import json
import re
import sys
import time

TTY_RE = re.compile(r"^(wincon|wt):(\d+)$")

ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200
KEY_EVENT = 0x0001
LEFT_CTRL_PRESSED = 0x0008
SHIFT_PRESSED = 0x0010

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_DELETE = 0x2E

CSI_TO_VK = {
    "\x1b[A": (VK_UP, 0, 0),
    "\x1b[B": (VK_DOWN, 0, 0),
    "\x1b[C": (VK_RIGHT, 0, 0),
    "\x1b[D": (VK_LEFT, 0, 0),
    "\x1b[H": (VK_HOME, 0, 0),
    "\x1b[F": (VK_END, 0, 0),
    "\x1b[3~": (VK_DELETE, 0, 0),
    "\x1b[5~": (VK_PRIOR, 0, 0),
    "\x1b[6~": (VK_NEXT, 0, 0),
    "\x1b[Z": (VK_TAB, 0x09, SHIFT_PRESSED),
    "\x1bb": (VK_LEFT, 0, LEFT_CTRL_PRESSED),
    "\x1bf": (VK_RIGHT, 0, LEFT_CTRL_PRESSED),
}


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", ctypes.c_short),
        ("Top", ctypes.c_short),
        ("Right", ctypes.c_short),
        ("Bottom", ctypes.c_short),
    ]


class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", COORD),
        ("dwCursorPosition", COORD),
        ("wAttributes", ctypes.c_uint16),
        ("srWindow", SMALL_RECT),
        ("dwMaximumWindowSize", COORD),
    ]


class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [
        ("bKeyDown", ctypes.c_int32),
        ("wRepeatCount", ctypes.c_uint16),
        ("wVirtualKeyCode", ctypes.c_uint16),
        ("wVirtualScanCode", ctypes.c_uint16),
        ("UnicodeChar", ctypes.c_uint16),
        ("dwControlKeyState", ctypes.c_uint32),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("KeyEvent", KEY_EVENT_RECORD), ("_pad", ctypes.c_uint32 * 4)]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [("EventType", ctypes.c_uint16), ("Event", _INPUT_UNION)]


def _utf16_units(text):
    raw = text.encode("utf-16-le")
    return [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]


def decode_input_events(text, vt_mode=True):
    """Convert terminal text or escape sequences into (vk, utf16_code_unit, ctrl_state) tuples."""
    if not text:
        return []
    events = []
    if vt_mode:
        for unit in _utf16_units(text):
            if unit == 0x0D:
                events.append((VK_RETURN, unit, 0))
            elif unit == 0x09:
                events.append((VK_TAB, unit, 0))
            elif unit == 0x1B:
                events.append((VK_ESCAPE, unit, 0))
            elif unit == 0x7F:
                events.append((VK_BACK, unit, 0))
            elif 1 <= unit <= 26:
                events.append((0x40 + unit, unit, LEFT_CTRL_PRESSED))
            else:
                events.append((0, unit, 0))
        return events

    clean = text.replace("\x1b[200~", "").replace("\x1b[201~", "")
    i, n = 0, len(clean)
    while i < n:
        matched = False
        if clean[i] == "\x1b":
            for seq, ev in CSI_TO_VK.items():
                if clean.startswith(seq, i):
                    events.append(ev)
                    i += len(seq)
                    matched = True
                    break
            if matched:
                continue
        ch = clean[i]
        i += 1
        code = ord(ch)
        if ch == "\r":
            events.append((VK_RETURN, 0x0D, 0))
        elif ch == "\n":
            events.append((VK_RETURN, 0x0D, SHIFT_PRESSED))
        elif ch == "\t":
            events.append((VK_TAB, 0x09, 0))
        elif ch == "\x1b":
            events.append((VK_ESCAPE, 0x1B, 0))
        elif ch == "\x7f":
            events.append((VK_BACK, 0x08, 0))
        elif 1 <= code <= 26:
            events.append((0x40 + code, code, LEFT_CTRL_PRESSED))
        else:
            for unit in _utf16_units(ch):
                events.append((0, unit, 0))
    return events


def _setup_win32():
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)

    k32.FreeConsole.argtypes = []
    k32.FreeConsole.restype = wintypes.BOOL
    k32.AttachConsole.argtypes = [wintypes.DWORD]
    k32.AttachConsole.restype = wintypes.BOOL
    k32.GetConsoleWindow.argtypes = []
    k32.GetConsoleWindow.restype = wintypes.HWND
    k32.GetConsoleProcessList.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
    k32.GetConsoleProcessList.restype = wintypes.DWORD
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO)]
    k32.GetConsoleScreenBufferInfo.restype = wintypes.BOOL
    k32.ReadConsoleOutputCharacterW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
                                                COORD, ctypes.POINTER(wintypes.DWORD)]
    k32.ReadConsoleOutputCharacterW.restype = wintypes.BOOL
    k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetConsoleMode.restype = wintypes.BOOL
    k32.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(INPUT_RECORD), wintypes.DWORD,
                                       ctypes.POINTER(wintypes.DWORD)]
    k32.WriteConsoleInputW.restype = wintypes.BOOL
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL

    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [wintypes.HWND]
    u32.IsIconic.restype = wintypes.BOOL
    u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.ShowWindow.restype = wintypes.BOOL
    u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    u32.SetForegroundWindow.restype = wintypes.BOOL
    u32.BringWindowToTop.argtypes = [wintypes.HWND]
    u32.BringWindowToTop.restype = wintypes.BOOL
    u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u32.PostMessageW.restype = wintypes.BOOL
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    return k32, u32


def _pid_alive(k32, pid):
    from ctypes import wintypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == STILL_ACTIVE)
    finally:
        k32.CloseHandle(h)


def _console_has_pid(k32, pid):
    from ctypes import wintypes
    buf = (wintypes.DWORD * 64)()
    count = k32.GetConsoleProcessList(buf, 64)
    if count > 64:
        buf = (wintypes.DWORD * count)()
        count = k32.GetConsoleProcessList(buf, count)
    return any(buf[i] == pid for i in range(min(count, len(buf))))


def _attach(k32, pid):
    k32.FreeConsole()
    if not k32.AttachConsole(pid):
        return False
    if not _console_has_pid(k32, pid):
        k32.FreeConsole()
        return False
    return True


def _read_screen(k32):
    from ctypes import wintypes
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    FILE_SHARE_READ, FILE_SHARE_WRITE = 0x00000001, 0x00000002
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    h = k32.CreateFileW("CONOUT$", GENERIC_READ | GENERIC_WRITE,
                        FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if not h or h == INVALID_HANDLE_VALUE:
        return None
    try:
        csbi = CONSOLE_SCREEN_BUFFER_INFO()
        if not k32.GetConsoleScreenBufferInfo(h, ctypes.byref(csbi)):
            return None
        left = csbi.srWindow.Left
        top = csbi.srWindow.Top
        right = csbi.srWindow.Right
        bottom = csbi.srWindow.Bottom
        cols = max(1, right - left + 1)
        rows = max(1, bottom - top + 1)
        buf = ctypes.create_unicode_buffer(cols + 1)
        nread = wintypes.DWORD(0)
        lines = []
        for y in range(top, bottom + 1):
            if k32.ReadConsoleOutputCharacterW(h, buf, cols, COORD(left, y), ctypes.byref(nread)):
                lines.append(buf.value[:nread.value].rstrip())
            else:
                lines.append("")
        return {"screen": "\n".join(lines), "cols": cols, "rows": rows}
    finally:
        k32.CloseHandle(h)


def _write_input(k32, text):
    from ctypes import wintypes
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    FILE_SHARE_READ, FILE_SHARE_WRITE = 0x00000001, 0x00000002
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    h = k32.CreateFileW("CONIN$", GENERIC_READ | GENERIC_WRITE,
                        FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if not h or h == INVALID_HANDLE_VALUE:
        return False
    try:
        mode = wintypes.DWORD(0)
        vt_mode = bool(k32.GetConsoleMode(h, ctypes.byref(mode)) and (mode.value & ENABLE_VIRTUAL_TERMINAL_INPUT))
        events = decode_input_events(text, vt_mode=vt_mode)
        if not events:
            return True
        records = []
        for vk, unit, ctrl in events:
            for down in (1, 0):
                rec = INPUT_RECORD()
                rec.EventType = KEY_EVENT
                rec.Event.KeyEvent.bKeyDown = down
                rec.Event.KeyEvent.wRepeatCount = 1
                rec.Event.KeyEvent.wVirtualKeyCode = vk
                rec.Event.KeyEvent.wVirtualScanCode = 0
                rec.Event.KeyEvent.UnicodeChar = unit
                rec.Event.KeyEvent.dwControlKeyState = ctrl
                records.append(rec)
        written = wintypes.DWORD(0)
        batch = 256
        for offset in range(0, len(records), batch):
            chunk = records[offset:offset + batch]
            arr = (INPUT_RECORD * len(chunk))(*chunk)
            if not k32.WriteConsoleInputW(h, arr, len(chunk), ctypes.byref(written)):
                return False
        return True
    finally:
        k32.CloseHandle(h)


def _ancestor_pids(pid):
    from ctypes import wintypes
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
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

    parents = {}
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    chain, cur = [], pid
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        cur = parents.get(cur, 0)
    return chain


def _focus_window(k32, u32, pid):
    from ctypes import wintypes
    SW_RESTORE, SW_SHOW = 9, 5

    def bring(hwnd):
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, SW_RESTORE)
        else:
            u32.ShowWindow(hwnd, SW_SHOW)
        u32.BringWindowToTop(hwnd)
        u32.SetForegroundWindow(hwnd)

    hwnd = k32.GetConsoleWindow()
    if hwnd and u32.IsWindowVisible(hwnd):
        bring(hwnd)
        return True

    ancestors = set(_ancestor_pids(pid))
    found = []
    ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(h, _lp):
        if u32.IsWindowVisible(h):
            wpid = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(h, ctypes.byref(wpid))
            if wpid.value in ancestors:
                found.append(h)
                return False
        return True

    u32.EnumWindows.argtypes = [ENUM_PROC, wintypes.LPARAM]
    u32.EnumWindows.restype = wintypes.BOOL
    u32.EnumWindows(ENUM_PROC(callback), 0)
    if found:
        bring(found[0])
        return True
    return False


def _terminal_label(tty):
    return "Windows Terminal" if tty.startswith("wt:") else "Console"


def handle(request):
    k32, u32 = _setup_win32()
    action = request.get("action")
    if action == "scan":
        found = {}
        for tty in request.get("ttys") or ():
            m = TTY_RE.fullmatch(str(tty))
            if not m:
                continue
            pid = int(m[2])
            if not _attach(k32, pid):
                continue
            snap = _read_screen(k32)
            k32.FreeConsole()
            if snap is None:
                continue
            found[tty] = {
                "pane": f"wincon:{pid}",
                "screen": snap["screen"],
                "cols": snap["cols"],
                "rows": snap["rows"],
                "terminal": _terminal_label(tty),
                "inputMode": "raw",
            }
        return {"terminals": found}

    tty = request.get("tty") or ""
    pane = request.get("pane") or ""
    m = TTY_RE.fullmatch(tty)
    if not m or pane != f"wincon:{m[2]}":
        return {"ok": True} if action == "close" else {"error": "This console has closed."}
    pid = int(m[2])
    label = _terminal_label(tty)

    if action == "close":
        if _attach(k32, pid):
            WM_CLOSE = 0x0010
            hwnd = k32.GetConsoleWindow()
            if hwnd and u32.IsWindowVisible(hwnd):
                u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            k32.FreeConsole()
        return {"ok": True}

    if action == "focus":
        if not _attach(k32, pid):
            return {"error": f"This {label} window has closed."}
        _focus_window(k32, u32, pid)
        k32.FreeConsole()
        return {"ok": True}

    if not _attach(k32, pid):
        return {"error": f"This {label} window has closed."}
    try:
        if action == "read":
            snap = _read_screen(k32)
            if snap is None:
                return {"error": f"This {label} window has closed."}
            return {
                "pane": pane,
                "screen": snap["screen"],
                "cols": snap["cols"],
                "rows": snap["rows"],
                "terminal": label,
                "inputMode": "raw",
            }

        req_pid = request.get("pid")
        if req_pid != pid or not _pid_alive(k32, pid):
            return {"error": "Agent is no longer running."}
        before = _read_screen(k32)
        if before is None:
            return {"error": f"This {label} window has closed."}
        if before["screen"] != request.get("screen", ""):
            return {"error": "The prompt changed. Review it before sending input."}

        if action == "line":
            if not _write_input(k32, (request.get("text") or "") + "\r"):
                return {"error": f"Could not write to {label}."}
            time.sleep(0.03)
            after = _read_screen(k32) or {}
            return {"ok": True, **{k: after[k] for k in ("screen", "cols", "rows") if k in after}}

        if action == "keys":
            steps = request.get("steps")
            if not isinstance(steps, list) or not steps:
                return {"error": "Unknown action."}
            for idx, step in enumerate(steps):
                if step.get("pause") and idx > 0:
                    time.sleep(0.015)
                chunk = ("\x1b[200~" + step["text"] + "\x1b[201~") if step.get("paste") else step["text"]
                if not _write_input(k32, chunk):
                    return {"error": f"Could not write to {label}."}
            time.sleep(0.03)
            after = _read_screen(k32) or {}
            return {"ok": True, **{k: after[k] for k in ("screen", "cols", "rows") if k in after}}

        paste = action in ("paste", "reply")
        if not paste and action != "type":
            return {"error": "Unknown action."}
        chunk = ("\x1b[200~" + request["text"] + "\x1b[201~") if paste else request["text"]
        if not _write_input(k32, chunk):
            return {"error": f"Could not write to {label}."}
        if action != "reply":
            time.sleep(0.03)
            after = _read_screen(k32) or {}
            return {"ok": True, **{k: after[k] for k in ("screen", "cols", "rows") if k in after}}

        time.sleep(0.15)
        if not _pid_alive(k32, pid) or not _console_has_pid(k32, pid):
            return {"error": f"Terminal changed during paste. Check the draft in {label}."}
        if not _write_input(k32, "\r"):
            return {"error": f"Could not submit reply in {label}. Check the draft."}
        return {"ok": True}
    finally:
        k32.FreeConsole()


def main():
    if sys.platform != "win32":
        print(json.dumps({"error": "Windows console bridge requires Windows."}))
        return
    try:
        request = json.loads(sys.stdin.read())
        result = handle(request)
    except Exception:
        result = {"error": "Could not access Windows console."}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
