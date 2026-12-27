import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flagstop import sessions


class ToolUseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "thread.jsonl"

    def read(self, agent, *records):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in records) + '{"partial":')
        session = dict(agent=agent, sid="thread")
        sessions.read_log(session, self.path)
        return session["toolUse"]

    def test_claude_calls_only(self):
        def turn(name, **inputs):
            call = dict(type="tool_use", name=name, input=inputs)
            return dict(type="assistant", message=dict(content=[call]))

        skill = turn("Skill", skill="checks:review", args="private")
        result = self.read("claude", skill, skill, turn("mcp__plugin_maps_geo__find", query="private"),
                           turn("Read", file_path="/private/data"), turn("Skill", skill=["invalid"]),
                           dict(turn("Ignore"), isSidechain=True), dict(turn("Ignore"), isMeta=True),
                           dict(turn("Ignore"), sessionId="other"), dict(turn("Ignore"), type="user"),
                           dict(type="user", message=dict(content="Try mcp__unused__search")))
        self.assertEqual(result, dict(mcp=["plugin_maps_geo"], skills=["checks:review"],
                         plugins=["maps", "checks"], tools=["Skill", "Read", "plugin_maps_geo.find"]))

    def test_codex_calls_and_duplicate_events(self):
        def response(kind, **fields):
            return dict(type="response_item", payload=dict(type=kind, **fields))

        invocation = dict(server="docs", tool="lookup", arguments={"token": "private"})
        item = dict(type="McpToolCall", pluginId="guide@market", **invocation)
        result = self.read("codex", response("function_call", name="mcp__docs__lookup"),
                           response("function_call", namespace="mcp__docs", name="lookup"),
                           dict(type="event_msg", payload=dict(type="mcp_tool_call_end", invocation=invocation)),
                           dict(type="event_msg", payload=dict(type="item_completed", item=item)),
                           response("custom_tool_call", name="apply_patch", input="private"),
                           response("web_search_call", query="private"),
                           response("function_call_output", name="ignore", output="private"),
                           response("additional_tools", tools=[dict(name="unused")]),
                           response("function_call", name="ignore", thread_id="other"),
                           response("function_call", name="<img>"))
        self.assertEqual(result, dict(mcp=["docs"], plugins=["guide"],
                         tools=["web_search", "apply_patch", "docs.lookup"]))

    def test_claude_plugin_command(self):
        def command(text):
            return dict(type="user", message=dict(content=text))

        result = self.read("claude", command("<command-name>/help</command-name>"),
                           command("Discuss <command-name>/other:ignore</command-name>"),
                           command("<command-name>/docs:publish</command-name><command-args>private</command-args>"))
        self.assertEqual(result, dict(skills=["docs:publish"], plugins=["docs"]))

    def test_codex_skill_sources(self):
        path = "/private/plugins/cache/market/design/1/skills/layout/SKILL.md"
        def command(cmd):
            return dict(type="response_item", payload=dict(type="function_call", name="exec_command",
                        arguments=json.dumps(dict(cmd=cmd))))

        block = "<skill>\n<name>test</name>\n<path>/private/skills/test/SKILL.md</path>\n</skill>"
        result = self.read("codex", command("cat " + path), command("echo /skills/ignore/SKILL.md"),
                           dict(type="response_item", payload=dict(type="message", role="user",
                                content=[dict(type="input_text", text=block)])),
                           dict(type="event_msg", payload=dict(type="item_completed", item=dict(
                                type="UserMessage", content=[dict(type="skill", name="lint")]))))
        self.assertEqual(result, dict(skills=["lint", "test", "layout"], plugins=["design"], tools=["exec_command"]))

    def test_bounded_and_cached(self):
        calls = [dict(type="response_item", payload=dict(type="function_call", name="tool"+str(i)))
                 for i in range(40)]
        result = self.read("codex", *calls)
        self.assertEqual(result["tools"], ["tool"+str(i) for i in reversed(range(8, 40))])
        with patch("flagstop.sessions.json_lines", side_effect=AssertionError):
            session = dict(agent="codex")
            sessions.read_log(session, self.path)
            self.assertEqual(session["toolUse"], result)

    def test_agy_planner_mcp_and_skill(self):
        # Small length-delimited protobuf fields.
        def field(number, data):
            key = number * 8 + 2
            tag = bytes([key]) if key < 128 else bytes([128 | (key & 127), key >> 7])
            return tag + bytes([len(data)]) + data

        calls = field(7, field(2, b"view_file")) + field(7, field(2, b"run_command"))
        planner = field(20, field(1, b"Hello") + calls)
        mcp = field(47, field(1, b"docs") + field(2, field(2, b"lookup")) + field(3, b"private"))
        skill = field(14, field(18, field(1, b"review")))
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type, step_payload)")
        db.executemany("INSERT INTO steps(step_type,step_payload) VALUES (?,?)",
                       [(15, planner), (38, mcp), (8, skill), (38, b"\xfa")])
        db.commit()
        db.close()
        messages, _, _, result = sessions.agy_messages(self.path, 1)
        self.assertEqual(messages[0]["text"], "Hello")
        self.assertEqual(result, dict(mcp=["docs"], skills=["review"], tools=["view_file", "run_command", "lookup"]))
