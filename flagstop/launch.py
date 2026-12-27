"""Offer choices for a new session and build the shell command that starts it."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from collections import defaultdict
from contextlib import suppress
from functools import lru_cache

from . import sessions, terminals

EFFORTS = ["low", "medium", "high", "xhigh", "max"]
AGY_BIN = shutil.which("agy") or str(sessions.HOME / ".local/bin/agy")
RECENT_DAYS = 30
ERRORS = (*sessions.READ_ERRORS, subprocess.SubprocessError)


def model(slug, label=None, efforts=()):
    return {"id": slug, "label": label or slug, "efforts": list(efforts)}


def claude_choices():
    # Claude Code has no model listing command. Its aliases track the latest models.
    return [model(name, name.title(), EFFORTS) for name in ("fable", "opus", "sonnet", "haiku")], EFFORTS


def codex_choices():
    cache = json.loads((sessions.CODEX / "models_cache.json").read_bytes())
    models = [model(m["slug"], m.get("display_name"),
                    [level["effort"] for level in m["supported_reasoning_levels"]])
              for m in cache["models"] if m.get("visibility") == "list"]
    # The default model isn't named, so only offer efforts that every model accepts.
    shared = [e for e in models[0]["efforts"] if all(e in m["efforts"] for m in models)]
    return models, shared


@lru_cache(maxsize=1)
def agy_models():
    kwargs = {"encoding": "utf-8", "errors": "replace"}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    output = subprocess.run([AGY_BIN, "models"], capture_output=True, text=True,
                            timeout=10, check=True, **kwargs).stdout
    # Listed models already include their effort level.
    return [model(*line.split("\t", 1)) for line in output.splitlines() if "\t" in line]


def agy_choices():
    return agy_models(), ["none", *EFFORTS]


CHOICES = {"claude": claude_choices, "codex": codex_choices, "agy": agy_choices}


def choices(agent):
    """Models and default-model efforts. An unreadable catalog leaves only the defaults."""
    models, efforts = [], []
    with suppress(*ERRORS):
        models, efforts = CHOICES[agent]()
    return {"models": models, "efforts": efforts}


def claude_history():
    for record in sessions.json_lines(sessions.CLAUDE / "history.jsonl"):
        yield record.get("project"), record.get("timestamp", 0) / 1000


def codex_history():
    with sessions.database(sessions.CODEX / "state_5.sqlite") as db:
        yield from db.execute("SELECT cwd, updated_at FROM threads WHERE source IN ('cli', 'vscode')"
                              " ORDER BY updated_at DESC LIMIT 500")


def agy_history():
    for record in sessions.json_lines(sessions.AGY / "history.jsonl"):
        yield record.get("workspace"), record.get("timestamp", 0) / 1000


def recent_directories(limit=8):
    """Existing directories, ranked by days used in the past month, then by last use."""
    cutoff = time.time() - RECENT_DAYS * 86400
    days, latest = defaultdict(set), defaultdict(float)
    for history in (claude_history, codex_history, agy_history):
        with suppress(*ERRORS):
            for path, at in history():
                if isinstance(path, str) and at >= cutoff:
                    days[path].add(int(at // 86400))
                    latest[path] = max(latest[path], at)
    ranked = sorted(days, key=lambda path: (len(days[path]), latest[path]), reverse=True)
    home = str(sessions.HOME)
    flags = re.I if os.name == "nt" else 0
    return [re.sub(f"^{re.escape(home)}(?=[/\\\\]|$)", "~", p, flags=flags)
            for p in ranked if os.path.isdir(p)][:limit]


def options():
    return {
        "agents": {agent: choices(agent) for agent in CHOICES},
        "directories": recent_directories(),
        "terminals": terminals.available(),
    }


def spec(agent, cwd, model_id="", effort="", resume=""):
    """Validate a request and return (directory, argv). Empty model and effort keep defaults."""
    if agent not in CHOICES:
        raise ValueError("Choose Claude Code, Codex or Antigravity.")
    path = os.path.expanduser(cwd) if isinstance(cwd, str) else ""
    # The command is typed into a terminal, where control characters act as keys.
    if (len(path) > 800 or re.search(r"[\x00-\x1f\x7f-\x9f]", path)
            or not os.path.isabs(path) or not os.path.isdir(path)):
        raise ValueError("Enter an existing directory.")
    catalog = choices(agent)
    efforts = catalog["efforts"]
    args = [agent]
    if resume:
        if agent != "claude" or not sessions.UUID.fullmatch(resume):
            raise ValueError("That session cannot be resumed.")
        args += ["--resume", resume]
    if model_id:
        chosen = next((m for m in catalog["models"] if m["id"] == model_id), None)
        if not chosen:
            raise ValueError("That model is not available.")
        efforts = chosen["efforts"]
        args += ["--model", model_id]
    if effort:
        if effort not in efforts:
            raise ValueError("That effort level is not available for this model.")
        args += ["-c", f"model_reasoning_effort={effort}"] if agent == "codex" else ["--effort", effort]
    return path, args


def command(agent, cwd, model_id="", effort="", resume=""):
    """Validate a request and build the shell command that starts it."""
    path, args = spec(agent, cwd, model_id, effort, resume)
    if os.name == "nt":
        quoted = "'" + path.replace("'", "''") + "'"
        ps_args = " ".join("'" + a.replace("'", "''") + "'" for a in args)
        return f"Set-Location -LiteralPath {quoted}; & {ps_args}"
    return f"cd -- {shlex.quote(path)} && {shlex.join(args)}"
