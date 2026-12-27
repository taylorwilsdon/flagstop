"""Discover interactive agents and read recent messages from their local stores."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from collections import defaultdict
from contextlib import closing, suppress
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import usage
from .tool_use import ToolUse, valid

HOME = Path.home()
CLAUDE = Path(os.getenv("CLAUDE_CONFIG_DIR", HOME / ".claude"))
CODEX = Path(os.getenv("CODEX_HOME", HOME / ".codex"))
AGY = HOME / ".gemini/antigravity-cli"
UUID = re.compile(r"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}")
READ_ERRORS = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError, AttributeError)


def processes():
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
            elif fd == "0" and re.fullmatch(r"/dev/ttys\d+", value):
                proc["tty"] = value
            elif value.endswith(".lock") and UUID.fullmatch(Path(value).stem):
                path = Path(value)
                if path.parent in (AGY / "presence", CODEX / "thread-writer-locks"):
                    proc["locks"].append(path.stem)
            elif value.endswith(".jsonl") and value.startswith(str(CODEX / "sessions/")):
                path = Path(value)
                if UUID.fullmatch(path.stem[-36:]):
                    proc["logs"][path.stem[-36:]] = path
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


def codex_starts(pids):
    # Exclude records from earlier processes that used the same PID.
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
                terminals[proc["cwd"]].append(proc["pid"])
        else:
            for sid, path in logs.items():
                with suppress(*READ_ERRORS):
                    cwd = codex_workspace(path)
                    if cwd:
                        shared[cwd][sid] = path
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


def agy(session, proc):
    if len(proc["locks"]) != 1:
        return
    sid = session["sid"] = proc["locks"][0]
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
                agy(session, proc)
            elif proc["cmd"] == "claude" or re.fullmatch(r"\d+\.\d+\.\d+", proc["cmd"]):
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
