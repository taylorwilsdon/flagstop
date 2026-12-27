"""Read-only child activity for the selected conversation."""
import re
import time
from contextlib import suppress
from functools import lru_cache
from pathlib import Path

from . import sessions
from .tool_history import arguments
from .tool_use import ToolUse, valid

LIMIT = 24
TAIL = 128 * 1024
ERRORS = (*sessions.READ_ERRORS, OverflowError, RecursionError)


def label(value):
    return " ".join(value.split())[:180] if isinstance(value, str) else ""


def status(value):
    if isinstance(value, dict):
        value = next(iter(value), "")
    return {"completed": "done", "failed": "failed", "errored": "failed", "error": "failed",
            "stopped": "stopped", "cancelled": "stopped", "shutdown": "stopped",
            "async_launched": "running", "running": "running", "in_progress": "running",
            "idle": "idle", "waiting": "waiting"}.get(label(value).lower(), "")


def claude_event(calls, record):
    if record.get("isSidechain") or record.get("isMeta"):
        return
    kind = record.get("type")
    parts = record.get("message", {}).get("content", []) if kind in ("assistant", "user") else []
    if kind == "queue-operation":
        parts = record.get("content")
    elif kind == "attachment":
        parts = record.get("attachment", {}).get("prompt")
    if isinstance(parts, str):
        parts = [dict(type="text", text=parts)]
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        key = part.get("id")
        if (kind == "assistant" and part.get("type") == "tool_use"
                and part.get("name") in ("Agent", "Task") and valid(key)):
            args = arguments(part.get("input"))
            calls[key] = dict(task=label(args.get("description")),
                              name=label(args.get("name") or args.get("subagent_type")),
                              model=label(args.get("model")))
            with suppress(*ERRORS):
                calls[key]["updated"] = sessions.timestamp(record.get("timestamp"))
        elif kind == "user" and part.get("type") == "tool_result":
            row = calls.get(part.get("tool_use_id"))
            if row is None:
                continue
            result = arguments(record.get("toolUseResult")) if len(parts) == 1 else {}
            state = status(result.get("status"))
            row.update(child=label(result.get("agentId")),
                       state="failed" if part.get("is_error") else state or "returned")
        elif kind in ("queue-operation", "attachment", "user") and part.get("type") == "text":
            text = part.get("text")
            if not isinstance(text, str) or not text.startswith("<task-notification>"):
                continue
            header = text[:2048].split("<summary>", 1)[0]
            call = re.search(r"<tool-use-id>([^<]+)</tool-use-id>", header)
            outcome = re.search(r"<status>(\w+)</status>", header)
            if call and outcome and status(outcome[1]):
                row = calls.get(call[1])
                if row is not None:
                    row["state"] = status(outcome[1])


def codex_event(calls, record):
    data = record.get("payload", {})
    kind, key = data.get("type"), data.get("call_id")
    if record.get("type") == "response_item":
        if kind == "function_call" and data.get("name") == "spawn_agent" and valid(key):
            args = arguments(data.get("arguments"))
            calls[key] = dict(task=label(args.get("task_name")), name=label(args.get("agent_type")),
                              model=label(args.get("model")))
        elif kind == "function_call_output":
            if not calls:
                return
            output = arguments(data.get("output"))
            if key in calls:
                row = calls[key]
                row.update(child=label(output.get("agent_id")) or row.get("child"),
                           task=label(output.get("task_name")) or row.get("task"),
                           name=label(output.get("nickname")) or row.get("name"))
            states = output.get("status")
            if isinstance(states, dict):
                for row in calls.values():
                    state = status(states.get(row.get("child")))
                    if state:
                        row["state"] = state
    elif record.get("type") == "event_msg":
        if kind == "collab_agent_spawn_end" and valid(key):
            row = calls.setdefault(key, {})
            row.update(child=label(data.get("new_thread_id")),
                       name=label(data.get("new_agent_nickname") or data.get("new_agent_role")) or row.get("name"),
                       state=status(data.get("status")))
        elif kind in ("item_started", "item_completed"):
            item = data.get("item", {})
            if item.get("type") != "CollabAgentToolCall":
                return
            key = item.get("id")
            ids = item.get("receiverThreadIds") or item.get("receiver_thread_ids")
            if item.get("tool") in ("spawnAgent", "spawn_agent") and valid(key):
                row = calls.setdefault(key, {})
                if isinstance(ids, list) and len(ids) == 1:
                    row["child"] = label(ids[0])
            for child, info in (item.get("agentsStates") or item.get("agents_states") or {}).items():
                for row in calls.values():
                    if row.get("child") == child:
                        row["state"] = status(info.get("status"))


@lru_cache(maxsize=24)
def dispatches(path, modified, agent, sid):
    calls = {}
    for record in sessions.json_lines(path, 1024 * 1024):
        with suppress(*ERRORS):
            if agent == "claude" and record.get("sessionId", sid) == sid:
                claude_event(calls, record)
            elif agent == "codex" and record.get("payload", {}).get("thread_id", sid) == sid:
                codex_event(calls, record)
            if len(calls) > LIMIT:
                del calls[next(iter(calls))]
    return calls


def actions(tools):
    return [" ".join(filter(None, (row["text"], row["target"])))
            for _, row in list(tools.history.calls.values())[-3:]]


@lru_cache(maxsize=96)
def child_activity(path, modified, sid, child, agent):
    tools = ToolUse()
    state = model = ""
    for record in sessions.json_lines(path, TAIL):
        with suppress(*ERRORS):
            kind = record.get("type")
            if agent == "claude":
                if (kind != "assistant" or record.get("agentId", child) != child
                        or record.get("sessionId", sid) != sid or record.get("isMeta")):
                    continue
                msg = record["message"]
                model = label(msg.get("model")) or model
                for part in msg.get("content", []):
                    if isinstance(part, dict) and part.get("type") == "tool_use":
                        tools.call(part.get("name"), part.get("input"), key=part.get("id"))
            else:
                payload = record["payload"]
                if payload.get("thread_id", child) != child:
                    continue
                if kind == "event_msg":
                    state = {"task_started": "running", "turn_started": "running",
                             "task_complete": "idle", "turn_complete": "idle",
                             "turn_aborted": "stopped", "task_aborted": "stopped"}.get(payload.get("type"), state)
                tools.codex(kind, payload)
    return actions(tools), state, model


def enrich(row, path, sid, child, agent):
    if not path or path.is_symlink() or not path.is_file():
        return
    modified = path.stat().st_mtime_ns
    tools, state, model = child_activity(path, modified, sid, child, agent)
    row.update(tools=tools, updated=max(row.get("updated", 0), modified // 1000000))
    if model:
        row["model"] = model
    if state and row.get("state") not in ("failed", "stopped", "done"):
        row["state"] = state


@lru_cache(maxsize=96)
def metadata(path, modified):
    with path.open("rb") as stream:
        return arguments(stream.read(16385).decode())


def claude_children(sid, path, calls):
    folder = path.with_suffix("") / "subagents"
    if folder.parent.is_symlink() or folder.is_symlink() or not folder.is_dir():
        return
    children = {}
    for file in folder.iterdir():
        match = re.fullmatch(r"agent-([\w-]+)\.(?:meta\.json|jsonl)", file.name)
        if match and not file.is_symlink():
            with suppress(OSError):
                children[match[1]] = max(children.get(match[1], 0), file.stat().st_mtime_ns)
    keys = {v["child"]: k for k, v in calls.items() if v.get("child")}
    for child in sorted(children, key=children.get, reverse=True)[:LIMIT]:
        meta = folder / f"agent-{child}.meta.json"
        info = {}
        with suppress(*ERRORS):
            if not meta.is_symlink() and meta.is_file():
                info = metadata(meta, meta.stat().st_mtime_ns)
        key = keys.get(child) or label(info.get("toolUseId")) or child
        row = calls.setdefault(key, {})
        row.update(name=row.get("name") or label(info.get("agentType")),
                   task=row.get("task") or label(info.get("description")),
                   model=label(info.get("model")) or row.get("model"), updated=children[child] // 1000000)
        if info.get("finished") is True and row.get("state") not in ("failed", "stopped"):
            row["state"] = "done"
        with suppress(*ERRORS):
            enrich(row, folder / f"agent-{child}.jsonl", sid, child, "claude")
        if row.get("state") in (None, "returned"):
            row["state"] = "running"


def codex_children(sid, calls):
    with sessions.database(sessions.CODEX / "state_5.sqlite") as db:
        rows = db.execute("""SELECT t.id,t.agent_path,t.agent_nickname,t.agent_role,t.model,t.rollout_path,
                             t.updated_at,e.status FROM thread_spawn_edges e JOIN threads t ON t.id=e.child_thread_id
                             WHERE e.parent_thread_id=? ORDER BY t.updated_at DESC LIMIT ?""", (sid, LIMIT)).fetchall()
    for child, agent_path, nick, role, model, path, updated, edge in rows:
        with suppress(*ERRORS):
            task = label(agent_path).rsplit("/", 1)[-1]
            key = next((k for k, v in calls.items() if v.get("child") == child), None)
            if not key and task:
                matches = [k for k, v in calls.items() if v.get("task") == task and not v.get("child")]
                if len(matches) == 1:
                    key = matches[0]
            row = calls.setdefault(key or child, {})
            row.update(child=child, task=row.get("task") or task, name=label(nick or role) or row.get("name"),
                       model=label(model) or row.get("model"), updated=int(updated or 0) * 1000)
            if edge == "closed" and not row.get("state"):
                row["state"] = "stopped"
            root = sessions.CODEX / "sessions"
            if path and Path(path).resolve().is_relative_to(root.resolve()) and Path(path).stem.endswith(child):
                enrich(row, Path(path), sid, child, "codex")


@lru_cache(maxsize=48)
def agy_actions(path, revision):
    tools = ToolUse()
    with sessions.database(path) as db:
        rows = db.execute("""SELECT metadata FROM steps WHERE idx > (SELECT max(idx) FROM steps)-16
                             AND length(metadata)<=8192 ORDER BY idx""")
        for (data,) in rows:
            with suppress(*ERRORS):
                call = sessions.protobuf_field(data, 4)
                tools.call(sessions.protobuf_field(call, 2).decode(), sessions.protobuf_field(call, 3).decode(),
                           key=sessions.protobuf_field(call, 1).decode())
    return actions(tools)


def agy_children(sid, calls):
    with sessions.database(sessions.AGY / "conversation_summaries.db") as db:
        rows = db.execute("""SELECT conversation_id,agent_name,title,status,last_modified_time,killed
                             FROM conversation_summaries WHERE parent_conversation_id=?
                             ORDER BY last_modified_time DESC LIMIT ?""", (sid, LIMIT)).fetchall()
    for child, name, title, state, modified, killed in rows:
        with suppress(*ERRORS):
            calls[child] = dict(name=label(name), task=label(title),
                                state="stopped" if killed else status(label(state).split("_")[-1]),
                                updated=sessions.timestamp(modified))
            if sessions.UUID.fullmatch(child):
                path = sessions.AGY / "conversations" / (child + ".db")
                if path.is_file() and not path.is_symlink():
                    calls[child]["tools"] = agy_actions(path, modified)


def recent(session, path):
    sid, agent = session.get("sid"), session.get("agent")
    if not sid:
        return []
    calls = {}
    if path and agent in ("claude", "codex"):
        with suppress(*ERRORS):
            cached = dispatches(path, path.stat().st_mtime_ns, agent, sid)
            calls = {k: v.copy() for k, v in cached.items()}
    with suppress(*ERRORS):
        if agent == "claude" and path:
            claude_children(sid, path, calls)
        elif agent == "codex":
            codex_children(sid, calls)
        elif agent == "agy":
            agy_children(sid, calls)
    rows = []
    for key in reversed(calls):
        row = calls[key]
        # A stopped terminal can leave an unfinished sidechain behind.
        if agent == "claude" and row.get("state") == "running" and time.time() - row.get("updated", 0) / 1000 >= 120:
            row["state"] = "unknown"
        rows.append(dict(id=key, name=row.get("name") or "Agent", task=row.get("task") or "",
                         model=row.get("model") or "", status=row.get("state") or "unknown",
                         updated=row.get("updated", 0), tools=row.get("tools", [])))
    rows.sort(key=lambda row: (row["status"] == "running", row["updated"]), reverse=True)
    return rows[:LIMIT]
