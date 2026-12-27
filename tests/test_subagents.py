import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from flagstop import server, sessions, subagents


def write(path, *records):
    path.write_text("".join(json.dumps(record) + "\n" for record in records) + '{"partial":')


def assistant(*blocks, **fields):
    return dict(type="assistant", message=dict(content=blocks), **fields)


def call(key, name, **args):
    return dict(type="tool_use", id=key, name=name, input=args)


def response(kind, **args):
    return dict(type="response_item", payload=dict(type=kind, **args))


class SubagentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "parent.jsonl"
        self.folder = self.root / "parent/subagents"
        self.folder.mkdir(parents=True)
        for name in ("AGY", "CODEX"):
            mock = patch.object(sessions, name, self.root)
            mock.start()
            self.addCleanup(mock.stop)

    def rows(self, agent="claude"):
        return subagents.recent(dict(sid="parent", agent=agent), self.path)

    def test_parallel_claude_children_refresh_without_parent_change(self):
        write(self.path, assistant(call("a", "Agent", description="Audit", prompt="private"),
                                   call("b", "Task", description="Tests")),
              assistant(call("c", "Agent"), isSidechain=True),
              assistant(call("d", "Agent"), sessionId="other"),
              dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id="b")]),
                   toolUseResult=dict(status="async_launched", agentId="child")),
              dict(type="attachment", attachment=dict(prompt="<task-notification><tool-use-id>b</tool-use-id>"
                   "<status>failed</status><summary>private</summary></task-notification>")))
        meta = self.folder / "agent-one.meta.json"
        meta.write_text(json.dumps(dict(agentType="Explore", toolUseId="a")))
        log = self.folder / "agent-one.jsonl"
        write(log, assistant(call("x", "Bash", command="git diff --private"), isSidechain=True, agentId="one"),
              assistant(call("y", "Read", file_path="private"), sessionId="other"))
        (self.folder / "agent-child.meta.json").write_text('{"finished":true}')
        rows = self.rows()
        self.assertEqual([(r["task"], r["status"]) for r in rows], [("Audit", "running"), ("Tests", "failed")])
        self.assertEqual((rows[0]["name"], rows[0]["tools"]), ("Explore", ["Bash git diff"]))
        self.assertNotIn("private", json.dumps(rows))
        with patch("flagstop.sessions.json_lines", side_effect=AssertionError):
            self.assertEqual(rows, self.rows())
        write(log, assistant(call("z", "Read", file_path="/private/test.py")))
        meta.write_text(json.dumps(dict(toolUseId="a", finished=True)))
        row = next(r for r in self.rows() if r["id"] == "a")
        self.assertEqual((row["status"], row["tools"]), ("done", ["Read test.py"]))

    def test_claude_metadata_without_parent_and_stale_partial_logs(self):
        for i in range(30):
            meta = self.folder / f"agent-{i}.meta.json"
            meta.write_text(json.dumps(dict(description="Review", finished=True)))
            os.utime(meta, (i, i))
        path = self.folder / "agent-old.jsonl"
        path.write_text("broken")
        os.utime(path, (100, 100))
        rows = self.rows()
        self.assertEqual(len(rows), subagents.LIMIT)
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertEqual(rows[1]["task"], "Review")
        self.assertEqual(rows[1]["status"], "done")

    def test_codex_children_use_parent_edges_and_named_calls(self):
        (self.root / "sessions").mkdir()
        path = self.root / "sessions/rollout-child.jsonl"
        write(path, dict(type="event_msg", payload=dict(type="task_started")),
              response("function_call", name="exec_command", arguments='{"cmd":"npm test --private"}'))
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as db:
            db.executescript("""
                CREATE TABLE threads(id,agent_path,agent_nickname,agent_role,model,rollout_path,updated_at);
                CREATE TABLE thread_spawn_edges(parent_thread_id,child_thread_id,status);
                INSERT INTO thread_spawn_edges VALUES('parent','child','open'),('other','unrelated','open');
                INSERT INTO threads VALUES('unrelated','/private','private','','','',10);
            """)
            db.execute("INSERT INTO threads VALUES('child','/root/review','Atlas','','model',?,3)", (str(path),))
            db.commit()
        write(self.path, response("function_call", call_id="a", name="spawn_agent",
                                  arguments='{"task_name":"review","message":"private"}'),
              response("function_call_output", call_id="a", output='{"task_name":"review"}'),
              response("function_call", call_id="b", name="spawn_agent", thread_id="other"))
        rows = self.rows("codex")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["name"], row["task"], row["status"]), ("Atlas", "review", "running"))
        self.assertEqual(row["tools"], ["exec_command npm test"])
        self.assertNotIn("private", json.dumps(rows))
        write(path, dict(type="event_msg", payload=dict(type="task_complete")))
        self.assertEqual(self.rows("codex")[0]["status"], "idle")
        self.assertEqual(subagents.recent(dict(agent="codex", sid=""), self.path), [])

    def test_codex_event_only_status_is_separate_from_spawn_success(self):
        write(self.path, response("function_call", name="spawn_agent", call_id="a", arguments="{}"),
              response("function_call_output", call_id="a", output='{"agent_id":"one","nickname":"Ada"}'),
              response("function_call_output", call_id="wait", output='{"status":{"one":{"completed":"private"}}}'),
              dict(type="event_msg", payload=dict(type="item_completed", item=dict(
                  type="CollabAgentToolCall", id="b", tool="spawnAgent", status="completed",
                  receiverThreadIds=["two"], agentsStates={"two": {"status": "running"}}))))
        rows = self.rows("codex")
        self.assertEqual([(r["id"], r["status"]) for r in rows], [("b", "running"), ("a", "done")])
        self.assertNotIn("private", json.dumps(rows))

    def test_agy_links_and_step_metadata(self):
        child = "11111111-1111-1111-1111-111111111111"
        with closing(sqlite3.connect(self.root / "conversation_summaries.db")) as db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id,agent_name,title,status,"
                       "last_modified_time,killed,parent_conversation_id)")
            db.execute("INSERT INTO conversation_summaries VALUES(?,'Explorer','','CASCADE_RUN_STATUS_RUNNING',"
                       "'2026-01-01T00:00:00Z',0,'parent')", (child,))
            db.execute("INSERT INTO conversation_summaries VALUES('x','private','','IDLE','',0,'other')")
            db.commit()
        (self.root / "conversations").mkdir()
        with closing(sqlite3.connect(self.root / "conversations" / (child + ".db"))) as db:
            db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY,metadata)")
            db.execute("INSERT INTO steps VALUES(1,?)", (b'\x22\x0b\x12\x09view_file',))
            db.commit()
        row, = self.rows("agy")
        self.assertEqual((row["name"], row["status"], row["tools"]), ("Explorer", "running", ["view_file"]))

    @patch("flagstop.server.iterm", return_value={})
    @patch("flagstop.server.discover")
    def test_view_keeps_logs_private_and_only_reads_selected_session(self, discover, bridge):
        write(self.path, assistant(call("a", "Agent", description="Review")))
        session = dict(tty="/dev/ttys001", messages=[], updated=0, cwd="/tmp", status="idle",
                       _log=self.path, agent="claude")
        discover.return_value = [dict(session, id=sid, sid=sid) for sid in ("other", "parent")]
        app = server.Flagstop()
        with patch.object(app.git, "views", return_value={}):
            view = app.view("parent")
        self.assertEqual(view["detail"]["subagents"][0]["task"], "Review")
        self.assertNotIn("_log", json.dumps(view))
        self.assertNotIn("subagents", json.dumps(view["sessions"]))
