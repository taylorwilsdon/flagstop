import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flagstop import sessions, usage


class UsageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "thread.jsonl"

    def read(self, agent, *records):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in records) + '{"partial":')
        session = dict(agent=agent, sid="thread")
        sessions.read_log(session, self.path)
        return session["usage"]

    def test_codex_cumulative_and_rate_only_events(self):
        limits = dict(plan_type="plus", primary=dict(window_minutes=300, used_percent=12.5,
                      resets_at=2000000000), secondary=None, credits={"balance": "private"})
        def event(info, limits=None):
            return dict(type="event_msg", payload=dict(type="token_count", info=info, rate_limits=limits))

        totals = dict(input_tokens=90, output_tokens=10, total_tokens=100, cached_input_tokens=40,
                      reasoning_output_tokens=5)
        result = self.read("codex", event(dict(total_token_usage=dict(total_tokens=55))),
                           event(dict(total_token_usage=totals)), event(None, limits),
                           event(None, dict(limit_id="review", plan_type="free")),
                           event(dict(total_token_usage=dict(total_tokens=-1))))
        self.assertEqual(result, dict(input=90, output=10, cached=40, written=0, total=100,
                         plan="Plus", windows=[dict(minutes=300, percent=12.5, reset=2000000000000)]))

    def test_codex_thread_records(self):
        def record(thread, total):
            return dict(type="token_usage_record", payload=dict(thread_id=thread,
                        thread_token_usage=dict(total_tokens=total), usage=dict(total_tokens=1)))
        other = dict(type="event_msg", payload=dict(type="token_count", thread_id="other",
                     info=dict(total_token_usage=dict(total_tokens=20)), rate_limits=dict(plan_type="pro")))
        self.assertEqual(self.read("codex", record("thread", 400), record("other", 80), other), {"total": 400})

    def test_shared_daemon_only_uses_unique_match(self):
        self.path.write_text(json.dumps(dict(type="session_meta", payload=dict(cwd="/demo"))) + "\n")
        db = sqlite3.connect(self.root / "state_5.sqlite")
        db.execute("CREATE TABLE threads(id, name, title, tokens_used)")
        db.execute("INSERT INTO threads VALUES ('thread', 'Example', '', 123)")
        db.commit()
        db.close()
        tui = dict(cmd="codex", pid=1, cwd="/demo", tty="/dev/ttys001", locks=[], logs={})
        daemon = dict(tui, pid=2, tty="", logs={"thread": self.path})
        procs = [tui, daemon]
        with patch.object(sessions, "CODEX", self.root), patch.object(sessions, "processes", return_value=procs), \
                patch.object(usage, "local_plans", return_value={}):
            self.assertEqual(sessions.discover()[0]["usage"], {"total": 123})
            procs.append(dict(tui, pid=3, tty="/dev/ttys002"))
            self.assertEqual([s["usage"] for s in sessions.discover()], [{}, {}])

    def test_shared_codex_terminals_match_current_unique_streams(self):
        db = sqlite3.connect(self.root / "logs_2.sqlite")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE logs(id INTEGER PRIMARY KEY, ts, ts_nanos, thread_id, process_uuid TEXT,
                              target, feedback_log_body);
            CREATE INDEX idx_logs_process_uuid_threadless_ts
            ON logs(process_uuid,ts DESC,ts_nanos DESC,id DESC) WHERE thread_id IS NULL;
        """)
        def stream(pid, text, ts=100):
            for chunk in (text[:50], text[50:]):
                db.execute("INSERT INTO logs VALUES(NULL,?,0,NULL,?,?,?)",
                           (ts, f"pid:{pid}:test", "codex_tui::markdown_stream",
                            "push_delta: " + json.dumps(chunk)))
            db.commit()

        logs = {}
        for sid, total in (("a", 100), ("b", 200)):
            path = logs[sid] = self.root / (sid + ".jsonl")
            records = [
                dict(type="session_meta", payload=dict(cwd="/demo")),
                dict(type="event_msg", timestamp="1970-01-01T00:01:40Z",
                     payload=dict(type="agent_message", message=sid * 90)),
                dict(type="event_msg", payload=dict(type="task_complete")),
                dict(type="token_usage_record", payload=dict(thread_token_usage=dict(total_tokens=total))),
            ]
            path.write_text("".join(json.dumps(r) + "\n" for r in records))
        tui = dict(cmd="codex", pid=1, cwd="/demo", tty="/dev/ttys001", locks=[], logs={})
        procs = [tui, dict(tui, pid=2, tty="/dev/ttys002"), dict(tui, pid=3, tty="", logs=logs)]
        stream(1, "b" * 90)
        stream(2, "a" * 90)
        starts = {1: 90, 2: 90}
        with patch.object(sessions, "CODEX", self.root), patch.object(sessions, "processes", return_value=procs), \
                patch.object(sessions, "codex_starts", return_value=starts), patch.object(usage, "local_plans", return_value={}):
            result = sessions.discover()
            self.assertEqual([(s["sid"], s["status"], s["usage"]["total"]) for s in result],
                             [("b", "idle", 200), ("a", "idle", 100)])
            self.assertEqual(result[0]["messages"][0]["text"], "b" * 90)
            starts[1] = 101
            self.assertEqual(sessions.discover()[0]["usage"], {})
            stream(1, "a" * 90, 101)
            self.assertFalse(any(s["sid"] for s in sessions.discover()))
            stream(1, "b" * 90, 200)
            self.assertFalse(sessions.discover()[0]["sid"])

    def test_claude_repeated_blocks_and_snapshot(self):
        msg = dict(type="assistant", message=dict(id="a", usage=dict(input_tokens=4,
                   cache_creation_input_tokens=6, cache_read_input_tokens=10, output_tokens=3)))
        result = self.read("claude", msg, msg, dict(msg, isSidechain=True),
                           dict(type="assistant", message={"usage": {"output_tokens": "bad"}}))
        self.assertEqual(result, dict(input=20, output=3, total=23, cached=10, written=6, source="claude"))
        snapshot = dict(type="cost-state", modelUsage=dict(first=dict(inputTokens=20, outputTokens=5),
                        second=dict(inputTokens=1, outputTokens=2, cacheReadInputTokens=10)))
        other = dict(msg, message=dict(msg["message"], id="b"))
        self.assertEqual(self.read("claude", msg, snapshot, snapshot, other, other)["total"], 61)
        with patch.object(sessions, "LOG_LIMIT", 260):
            self.assertEqual(self.read("claude", msg, msg, msg)["source"], "recent")

    def test_claude_owner_match_and_cache_isolation(self):
        config = self.root / ".claude.json"
        profile = dict(accountUuid="owner", organizationUuid="org", organizationType="claude_max",
                       organizationRateLimitTier="default_claude_max_5x", emailAddress="private")
        cache = dict(accountUuid="owner", utilization=dict(
                     five_hour=dict(utilization=0, resets_at="2030-12-01T12:00:00Z"),
                     seven_day=dict(utilization=75, resets_at="invalid")))
        config.write_text(json.dumps(dict(oauthAccount=profile, cachedUsageUtilization=cache)))
        self.assertFalse(usage.claude_plan(config, ("owner", "elsewhere")))
        self.assertFalse(usage.claude_plan(config, ("other", "org")))
        with patch.object(sessions, "HOME", self.root), patch.dict("os.environ", {}, clear=True):
            result = self.read("claude", dict(type="session-owner", accountUuid="owner", organizationUuid="org"))
            self.assertEqual(set(result), {"plan", "windows"})
            self.assertEqual(result["plan"], "Max 5x")
            self.assertEqual([w["percent"] for w in result["windows"]], [0])
            config.unlink()
            session = dict(agent="claude")
            sessions.read_log(session, self.path)
            self.assertFalse(session["usage"])

    def test_agy_generation_usage(self):
        # ModelUsageStats with input, output, writes, reads and a thinking subset.
        stats = bytes([16, 10, 24, 8, 32, 5, 40, 50, 72, 3])
        chat = bytes([34, len(stats)]) + stats + b"\xaa\x01\x05Model"
        data = bytes([10, len(chat)]) + chat
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE gen_metadata(idx INTEGER PRIMARY KEY, data BLOB)")
        db.executemany("INSERT INTO gen_metadata(data) VALUES (?)", [(data,), (b"\x0a\xff",), (data,)])
        totals, model = sessions.agy_usage(db)
        self.assertEqual(model, "Model")
        self.assertEqual(totals["total"], 146)
        self.assertEqual(totals["cached"], 100)
        with patch.object(sessions, "LOG_LIMIT", len(data)):
            totals, _ = sessions.agy_usage(db)
            self.assertEqual((totals["source"], totals["total"]), ("recent", 73))

    def test_estimates_and_configured_plans(self):
        path = self.root / "plans.json"
        path.write_text('{"agy": "Google AI Pro", "codex": "Pro"}')
        with patch.object(usage, "PLANS", path):
            plans = usage.local_plans()
        session = dict(agent="agy", sid="one", messages=[dict(text="hello")])
        usage.finish(session, plans)
        self.assertEqual(session["usage"], dict(total=2, source="text", configured=True, plan="Google AI Pro"))
        session.update(agent="codex", usage=dict(plan="Plus", total=0))
        usage.finish(session, plans)
        self.assertEqual(session["usage"], dict(plan="Plus", total=0))
        session.update(sid="", usage={})
        usage.finish(session, plans)
        self.assertFalse(session["usage"])
