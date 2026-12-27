import json
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from flagstop import history, pricing, sessions

SID = "00000000-0000-0000-0000-000000000000"


def ago(seconds):
    return datetime.fromtimestamp(time.time() - seconds, timezone.utc).isoformat()


def response(key, seconds, output):
    return dict(type="assistant", timestamp=ago(seconds), message=dict(
                id=key, model="opus", usage=dict(input_tokens=1, cache_read_input_tokens=9,
                                                 output_tokens=output)))


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("CLAUDE", "CODEX", "AGY"):
            patcher = patch.object(sessions, name, self.root / name)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name, *records, tail=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write("".join(json.dumps(r) + "\n" for r in records) + tail)
        return path

    def totals(self, tracker):
        return {(r["agent"], r["model"]): [c.get("total", 0) for c in r["counts"]]
                for r in tracker.summary()["rows"]}

    def test_claude_windows_duplicates_and_appends(self):
        recent, old = response("a", 60, 5), response("b", 2 * 86400, 10)
        partial = json.dumps(response("c", 60, 20))
        path = self.write("CLAUDE/projects/demo/one.jsonl", recent, recent, old,
                          response("d", 40 * 86400, 99), tail=partial[:20])
        self.write("CLAUDE/projects/demo/one/subagents/fork.jsonl", recent)
        tracker = history.History()
        self.assertEqual(self.totals(tracker), {("claude", "opus"): [15, 15, 35, 35]})
        with path.open("a") as f:
            f.write(partial[20:] + "\n")
        self.assertEqual(self.totals(tracker), {("claude", "opus"): [45, 45, 65, 65]})

    def test_costs_cache_tiers_and_unpriced_models(self):
        record = response("a", 60, 1_000_000)
        record["message"].update(model="claude-opus-5-5-20260101", usage=dict(
            input_tokens=1_000_000, cache_read_input_tokens=1_000_000, output_tokens=1_000_000,
            cache_creation_input_tokens=2_000_000,
            cache_creation=dict(ephemeral_1h_input_tokens=1_000_000)))
        self.write("CLAUDE/projects/demo/one.jsonl", record, response("b", 60, 5))
        costs = {r["model"]: r["counts"][0].get("cost") for r in history.History().summary()["rows"]}
        # Input, output, cache read, 5 minute write and 1 hour write.
        self.assertAlmostEqual(costs["claude-opus-5-5-20260101"], 4 + 20 + 0.2 + 5 + 8)
        self.assertIsNone(costs["opus"])

    def test_long_prompts_and_model_labels(self):
        counts = dict(input=200_000, output=0, cached=0, written=0)
        self.assertAlmostEqual(pricing.cost("claude-haiku-5-5", counts), 0.1)
        self.assertAlmostEqual(pricing.cost("claude-haiku-5-5", dict(counts, input=100_000)), 0.01)
        self.assertAlmostEqual(pricing.cost("Gemini 4 Neon (High)", counts), 0.6)
        self.assertAlmostEqual(pricing.cost("claude-sonnet-5-6", counts), 0.4)
        self.assertAlmostEqual(pricing.cost("gpt-5-codex", dict(input=1_000_000, output=1_000_000, cached=0, written=0)), 11.25)
        self.assertAlmostEqual(pricing.cost("gpt-5.4-2026-03-05", dict(input=300_000, output=0, cached=0, written=0)), 1.5)
        self.assertAlmostEqual(pricing.cost("gpt-5.6-sol", dict(input=300_000, output=0, cached=0, written=0)), 3.0)

    def test_codex_counts_each_request_once(self):
        def count(total, last):
            return dict(type="event_msg", timestamp=ago(7200), payload=dict(type="token_count", info=dict(
                        total_token_usage=dict(total_tokens=total),
                        last_token_usage=dict(input_tokens=last, output_tokens=0))))
        context = dict(type="turn_context", payload=dict(model="gpt"))
        self.write(f"CODEX/sessions/2030/rollout-{SID}.jsonl", context, count(10, 10), count(10, 10),
                   count(30, 20))
        self.assertEqual(self.totals(history.History()), {("codex", "gpt"): [0, 30, 30, 30]})

    def test_agy_request_time_comes_from_its_step(self):
        def varint(value):
            out = bytearray()
            while value > 127:
                out.append(value & 127 | 128)
                value >>= 7
            return bytes(out + bytes([value]))

        def field(number, value):
            return varint(number << 3 | 2) + varint(len(value)) + value

        stats = bytes([16, 10, 24, 5])
        request = field(1, field(4, stats) + field(19, b"gemini-4-hydrogen-tiered-high")
                        + field(21, b"Gemini Hydrogen (High)")) + field(2, bytes([3, 4]))
        created = field(1, b"\x08" + varint(int(time.time()) - 60))
        path = self.root / "AGY/conversations/one.db"
        path.parent.mkdir(parents=True)
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE steps(idx INTEGER, metadata BLOB)")
        db.execute("CREATE TABLE gen_metadata(idx INTEGER, data BLOB)")
        db.execute("INSERT INTO steps VALUES (3, ?)", (created,))
        db.execute("INSERT INTO gen_metadata VALUES (0, ?)", (request,))
        db.commit()
        db.close()
        log = history.History()
        self.assertEqual(self.totals(log), {("agy", "Gemini Hydrogen (High)"): [15, 15, 15, 15]})
        # The label has no version, so the price comes from the model ID.
        self.assertAlmostEqual(log.stats("24h")["totals"]["cost"], (10 * 1.5 + 5 * 7.5) / 1e6)

    def test_pricing_breakdown_and_cache_savings(self):
        counts = dict(input=4_000_000, output=1_000_000, cached=1_000_000, written=2_000_000, written_1h=1_000_000)
        info = pricing.breakdown("claude-opus-5-5-20260101", counts)
        self.assertAlmostEqual(info["cost_input"], 4.0)
        self.assertAlmostEqual(info["cost_cached"], 0.2)
        self.assertAlmostEqual(info["cost_written"], 5.0 + 8.0)
        self.assertAlmostEqual(info["cost_output"], 20.0)
        self.assertAlmostEqual(info["cost"], 37.2)
        self.assertAlmostEqual(info["cost_no_cache"], 16.0 + 20.0)
        self.assertEqual(info["long_context"], 0)
        long_info = pricing.breakdown("claude-haiku-5-5", dict(input=200_000, output=0, cached=0, written=0))
        self.assertEqual(long_info["long_context"], 1)
        self.assertIsNone(pricing.breakdown("unknown-model", counts))

    def test_stats_aggregation_filters_projects_streaks_and_records(self):
        # Primary Claude transcript with cwd and high cache hits across 2 days.
        now = time.time()
        def ts_ago(seconds):
            return datetime.fromtimestamp(now - seconds, timezone.utc).isoformat()

        def claude_msg(key, seconds, inp=100, cached=900, out=50, model="claude-opus-5-5", cwd="/work/alpha"):
            return dict(type="assistant", timestamp=ts_ago(seconds), cwd=cwd,
                        message=dict(id=key, model=model, usage=dict(
                            input_tokens=inp, cache_read_input_tokens=cached, output_tokens=out)))

        shared = claude_msg("m1", 300)
        self.write("CLAUDE/projects/alpha/main.jsonl",
                   shared,
                   claude_msg("m2", 180, inp=200, cached=1800, out=100),
                   claude_msg("m3", 86400 + 300, inp=100, cached=900, out=50))
        # Subagent transcript repeats m1 (must dedup to primary) and adds its own m4.
        self.write("CLAUDE/projects/alpha/main/subagents/sub.jsonl",
                   shared,
                   claude_msg("m4", 120, inp=50, cached=450, out=25))

        # Codex transcript in another workspace.
        codex_meta = dict(type="session_meta", payload=dict(cwd="/work/beta", thread_source="user"))
        codex_ctx = dict(type="turn_context", payload=dict(model="gpt-6.3-astra"))
        codex_tok = dict(type="event_msg", timestamp=ts_ago(240), payload=dict(
            type="token_count", info=dict(
                total_token_usage=dict(total_tokens=1500),
                last_token_usage=dict(input_tokens=1000, cached_input_tokens=800, output_tokens=500))))
        self.write(f"CODEX/sessions/2030/rollout-{SID}.jsonl", codex_meta, codex_ctx, codex_tok)

        tracker = history.History()
        data = tracker.stats(period="7d", now=now)
        self.assertEqual(data["period"], "7d")
        self.assertEqual(data["totals"]["requests"], 5)
        self.assertEqual(data["totals"]["sessions"], 3)
        # Bucket sum reconciles exactly with totals.
        self.assertEqual(sum(b["total"] for b in data["buckets"]), data["totals"]["total"])
        self.assertEqual(sum(b["requests"] for b in data["buckets"]), data["totals"]["requests"])
        # Cache savings must be positive for heavily cached Claude + Codex turns.
        self.assertGreater(data["totals"]["saved"], 0)
        # Subagent dedup kept m1 on primary, leaving only m4 on subagent.
        self.assertEqual(data["subagents"]["requests"], 1)
        self.assertEqual(data["subagents"]["total"], 525)
        # Projects ranked by total tokens.
        self.assertEqual([p["name"] for p in data["projects"]], ["alpha", "beta"])
        # Streak includes today and yesterday (2 consecutive days).
        self.assertEqual(data["streak"]["current"], 2)
        self.assertEqual(data["streak"]["active_days"], 2)
        # Records populated.
        self.assertEqual(data["records"]["heaviest_session"]["project"], "alpha")
        self.assertEqual(data["records"]["max_context"]["tokens"], 2000)
        self.assertIsNotNone(data["records"]["busiest_day"])
        self.assertIsNotNone(data["records"]["most_cached"])
        # Agent filter restricts totals/models while preserving filter pill counts for all agents.
        filtered = tracker.stats(period="7d", agent="codex", now=now)
        self.assertEqual(filtered["totals"]["requests"], 1)
        self.assertGreater(filtered["agents"]["claude"]["total"], 0)
        self.assertEqual(filtered["agents"]["codex"]["total"], 1500)
        # 24h comparison captures yesterday's m3 in previous period.
        day = tracker.stats(period="24h", agent="claude", now=now)
        self.assertEqual(day["totals"]["requests"], 3)
        self.assertEqual(day["previous"]["requests"], 1)
        # Validation rejects invalid parameters.
        with self.assertRaises(ValueError):
            tracker.stats(period="bogus")
        with self.assertRaises(ValueError):
            tracker.stats(agent="unknown")

    def test_long_periods_reach_older_transcripts(self):
        self.write("CLAUDE/projects/demo/one.jsonl", response("a", 60, 10),
                   response("b", 60 * 86400, 20), response("c", 200 * 86400, 30))
        tracker = history.History()
        tracker.summary()
        for period, tokens, days, buckets in (("30d", 20, 30, 30), ("90d", 50, 90, 90), ("all", 90, 201, 29)):
            with self.subTest(period):
                data = tracker.stats(period=period)
                self.assertEqual(data["totals"]["total"], tokens)
                self.assertEqual(sum(b["total"] for b in data["buckets"]), tokens)
                self.assertEqual((data["days"], len(data["buckets"])), (days, buckets))
                self.assertEqual(data["streak"]["window_days"], days)
                self.assertEqual(data["heatmap"]["period"], period)
                self.assertEqual(sum(c[0] for row in data["heatmap"]["grid"] for c in row), tokens)

    def test_all_time_without_history(self):
        data = history.History().stats(period="all")
        self.assertEqual((data["totals"]["total"], data["days"], len(data["buckets"])), (0, 1, 1))


if __name__ == "__main__":
    unittest.main()
