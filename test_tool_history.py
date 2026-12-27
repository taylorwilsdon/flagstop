import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import flagstop
import sessions
import usage


def response(kind, **fields):
    return dict(type="response_item", payload=dict(type=kind, **fields))


def event(kind, **fields):
    return dict(type="event_msg", payload=dict(type=kind, **fields))


def claude(role, *parts, **fields):
    return dict(type=role, message=dict(content=parts), **fields)


class ToolHistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "thread.jsonl"

    def read(self, agent, *records):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in records) + '{"partial":')
        session = dict(agent=agent, sid="thread")
        sessions.read_log(session, self.path)
        return session["messages"]

    def test_claude_parallel_calls_and_late_results(self):
        def call(key, path):
            return dict(type="tool_use", id=key, name="Read", input=dict(file_path="/private/" + path))

        rows = self.read("claude",
            claude("assistant", dict(type="text", text="Checking"), call("a", "one.py"), call("b", "two.py"),
                   timestamp="2026-01-01T00:00:00Z"),
            claude("user", dict(type="tool_result", tool_use_id="b", is_error=True, content="private")),
            claude("assistant", dict(type="text", text="Still checking")),
            claude("user", dict(type="tool_result", tool_use_id="a", content="private"),
                   toolUseResult={"file": {"numLines": 4, "content": "private"}}),
            claude("assistant", call("c", "hidden"), isSidechain=True))
        self.assertEqual([r["text"] for r in rows], ["Checking", "Read", "Read", "Still checking"])
        self.assertEqual([(r["target"], r["status"]) for r in rows[1:3]],
                         [("one.py", "success"), ("two.py", "failed")])
        self.assertEqual(rows[1]["result"], "4 lines")
        self.assertEqual(rows[1]["time"], rows[0]["time"])
        self.assertNotIn("private", json.dumps(rows))

    def test_codex_command_and_mcp_events_merge_by_id(self):
        item = dict(type="CommandExecution", id="a", command="git status --private")
        rows = self.read("codex", event("user_message", message="Go"),
            response("function_call", name="exec_command", call_id="a", arguments='{"cmd":"git status --private"}'),
            event("item_started", item=item),
            response("function_call", name="mcp__docs__lookup", call_id="b"),
            event("mcp_tool_call_end", call_id="b", invocation=dict(server="docs", tool="lookup"),
                  result={"Err": "private"}),
            event("agent_message", message="Done"),
            event("item_completed", item=dict(item, status="completed", exitCode=0)),
            response("function_call_output", call_id="a", output="private"),
            response("function_call_output", call_id="b", output="private"))
        self.assertEqual([r["text"] for r in rows], ["Go", "exec_command", "docs.lookup", "Done"])
        self.assertEqual((rows[1]["target"], rows[1]["status"], rows[1]["result"]),
                         ("git status", "success", "Exit 0"))
        self.assertEqual(rows[2]["status"], "failed")
        self.assertNotIn("private", json.dumps(rows))

    def test_codex_partial_and_unconfirmed_results(self):
        rows = self.read("codex",
            response("function_call_output", call_id="orphan", output="private"),
            response("function_call", call_id="1", name="exec_command", status="completed"),
            response("function_call_output", call_id="1", output="Process exited with code 2\nOutput:\nprivate"),
            response("custom_tool_call", call_id="2", name="apply_patch",
                     input="*** Begin Patch\n*** Update File: src/main.py\nprivate"),
            response("custom_tool_call_output", call_id="2", output="private"),
            response("function_call", call_id="3", name="Read", status="completed"),
            response("function_call_output", call_id="3", output="private", thread_id="other"),
            event("item_started", item=dict(type="CommandExecution", id="4")),
            event("item_completed", item=dict(type="FileChange", id="5", status="declined")))
        self.assertEqual([r["status"] for r in rows], ["failed", "returned", "unknown", "running", "cancelled"])
        self.assertEqual(rows[0]["result"], "Exit 2")
        self.assertEqual(rows[1]["target"], "main.py")
        self.assertNotIn("private", json.dumps(rows))

    def test_tool_traffic_preserves_messages_estimate_and_question(self):
        records = [event("agent_message", message="Why?")]
        records.extend(response("function_call", name="tool"+str(i)) for i in range(130))
        messages = self.read("codex", *records)
        self.assertEqual(len(messages), 121)
        self.assertEqual(messages[1]["text"], "tool10")
        session = dict(messages=messages, status="idle", cwd="/example", sid="thread", agent="codex")
        usage.finish(session, {})
        flagstop.decorate(session, {})
        self.assertEqual(session["usage"]["total"], 1)
        self.assertEqual(session["status"], "waiting")

    def test_tool_specific_results_do_not_treat_arbitrary_text_as_success(self):
        rows = self.read("codex",
            response("custom_tool_call", name="apply_patch", call_id="p"),
            response("custom_tool_call_output", call_id="p", output="apply_patch verification failed: private"),
            response("function_call", name="mcp__docs__get", call_id="m"),
            response("function_call_output", call_id="m", output="Exit code: 0"),
            event("exec_command_begin", call_id="a", command=["/bin/zsh", "-lc", "npm test --private"]),
            event("turn_aborted"))
        self.assertEqual([r["status"] for r in rows], ["failed", "returned", "unknown"])
        self.assertEqual(rows[-1]["target"], "npm test")
        self.assertNotIn("private", json.dumps(rows))

    def test_agy_execution_updates_planner_in_place(self):
        def field(number, data):
            key = number * 8 + 2
            tag = bytes([key]) if key < 128 else bytes([128 | (key & 127), key >> 7])
            return tag + bytes([len(data)]) + data

        call = field(1, b"id") + field(2, b"run_command")
        planner = field(20, field(1, b"Testing") + field(7, call))
        step = field(28, field(23, b"npm test --private") + bytes([48, 1]))
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type, step_payload, status, metadata)")
        db.executemany("INSERT INTO steps(step_type,step_payload,status,metadata) VALUES (?,?,?,?)",
                       [(15, planner, 3, None), (14, field(19, field(2, b"Next")), 3, None),
                        (21, step, 3, field(4, call))])
        db.commit()
        db.close()
        rows = sessions.agy_messages(self.path, 1)[0]
        self.assertEqual([r["text"] for r in rows], ["Testing", "run_command", "Next"])
        self.assertEqual((rows[1]["target"], rows[1]["status"], rows[1]["result"]), ("npm test", "failed", "Exit 1"))
