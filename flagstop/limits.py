"""Ask each agent's own CLI how much plan quota is left. No model requests are made."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import sessions

MAX_AGE = 300
MIN_AGE = 10  # even when a refresh is requested
TIMEOUT = 20
CLAUDE_LIMIT = re.compile(r"^Current (.+?): ([\d.]+)% used(?:.*?· resets ([^(\n]*[^(\s]))?", re.M)


def _search_path():
    parts = [os.environ.get("PATH", os.defpath), str(Path.home() / ".local/bin")]
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            parts.append(str(Path(appdata) / "npm"))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            parts.append(str(Path(local) / "Programs/Claude"))
        parts.append(str(Path.home() / ".cargo/bin"))
    else:
        parts.extend(["/opt/homebrew/bin", "/usr/local/bin",
                      *map(str, sorted(Path.home().glob(".nvm/versions/node/*/bin"), reverse=True))])
    return os.pathsep.join(parts)


# Background services (LaunchAgent, systemd, Windows Run) can omit user CLI install dirs.
SEARCH_PATH = _search_path()


def _subproc_kwargs():
    kwargs = {"encoding": "utf-8", "errors": "replace"}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def limit(label, used, resets=None):
    return dict(label=label, left=max(0, min(100, 100 - used)), resets=resets)


def window_name(minutes):
    return {300: "5h", 10080: "Week"}.get(minutes, f"{minutes}m")


def output(command, env):
    return subprocess.run(command, capture_output=True, text=True, check=True, timeout=TIMEOUT,
                          stdin=subprocess.DEVNULL, env=env, cwd=Path.home(), **_subproc_kwargs()).stdout


def claude(binary, env):
    # A local slash command: skip hooks and MCP servers, and save no session.
    result = json.loads(output([binary, "-p", "/usage", "--output-format", "json",
                                "--no-session-persistence", "--strict-mcp-config",
                                "--settings", '{"disableAllHooks":true}'], env))
    return [limit(name[0].upper() + name[1:], float(used), resets or None)
            for name, used, resets in CLAUDE_LIMIT.findall(result["result"])]


def codex(binary, env):
    requests = [dict(id=1, method="initialize",
                     params=dict(clientInfo=dict(name="flagstop", version="1"))),
                dict(method="initialized"),
                dict(id=2, method="account/rateLimits/read")]
    with subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, env=env, cwd=Path.home(),
                          **_subproc_kwargs()) as process:
        timer = threading.Timer(TIMEOUT, process.terminate)
        timer.start()
        try:
            process.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
            process.stdin.flush()
            for line in process.stdout:
                reply = json.loads(line)
                if reply.get("id") == 2:
                    windows = reply["result"]["rateLimits"]
                    return [limit(window_name(w["windowDurationMins"]), w["usedPercent"],
                                  w["resetsAt"] * 1000)
                            for w in (windows.get("primary"), windows.get("secondary")) if w]
        finally:
            timer.cancel()
            process.terminate()
    return []


def agy(binary, env):
    groups = json.loads(output([binary, "usage", "--json"], env))["command"]["data"]["groups"]
    return [limit(f"{group['name'].replace(' models', '').replace(' Models', '')} · "
                  f"{window_name(300 if bucket['window'] == '5h' else 10080)}",
                  100 * (1 - bucket["remaining_fraction"]),
                  sessions.timestamp(bucket.get("reset_time")) or None)
            for group in groups for bucket in group["buckets"]]


READERS = {"claude": claude, "codex": codex, "agy": agy}


def read(agent, binary):
    # npm installs need the node that sits beside them.
    env = dict(os.environ, PATH=os.path.dirname(binary) + os.pathsep + SEARCH_PATH)
    try:
        return READERS[agent](binary, env)
    except (*sessions.READ_ERRORS, subprocess.SubprocessError):
        return []


class Limits:
    def __init__(self):
        self.lock = threading.Lock()
        self.checked = float("-inf")
        self.result = {}

    def summary(self, refresh=False):
        """Return remaining quota by agent. An empty list means it could not be read."""
        with self.lock:
            if time.monotonic() - self.checked > (MIN_AGE if refresh else MAX_AGE):
                binaries = {agent: shutil.which(agent, path=SEARCH_PATH) for agent in READERS}
                installed = {agent: path for agent, path in binaries.items() if path}
                with ThreadPoolExecutor(len(READERS)) as pool:
                    agents = dict(zip(installed, pool.map(read, installed, installed.values())))
                self.result = dict(asOf=int(time.time() * 1000), agents=agents)
                self.checked = time.monotonic()
            return self.result
