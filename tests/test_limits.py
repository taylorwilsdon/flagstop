import json
import unittest
from unittest.mock import patch

from flagstop import limits


class LimitsTest(unittest.TestCase):
    def test_claude_reads_usage_report(self):
        report = ("Current session: 21% used · 4h of 5h · resets Dec 12 at 3:20pm (America/New_York)\n"
                  "Current week (all models): 100% used\n\nLast 24h · 37% of requests")
        with patch.object(limits, "output", return_value=json.dumps(dict(result=report))):
            self.assertEqual(limits.claude("claude", {}), [
                dict(label="Session", left=79, resets="Dec 12 at 3:20pm"),
                dict(label="Week (all models)", left=0, resets=None)])

    def test_agy_reads_quota_groups(self):
        bucket = dict(window="5h", remaining_fraction=0.25, reset_time="2030-01-01T00:00:00Z")
        data = dict(command=dict(data=dict(groups=[dict(name="Gemini Models", buckets=[bucket])])))
        with patch.object(limits, "output", return_value=json.dumps(data)):
            self.assertEqual(limits.agy("agy", {}),
                             [dict(label="Gemini · 5h", left=25, resets=1893456000000)])

    def test_answers_are_cached_and_failures_isolated(self):
        with patch.object(limits.shutil, "which", side_effect=lambda name, path: name != "agy" and name), \
                patch.object(limits, "output", side_effect=OSError) as claude, \
                patch.dict(limits.READERS, codex=lambda binary, env: [limits.limit("5h", 10)]):
            checker = limits.Limits()
            result = checker.summary()
            self.assertEqual(result["agents"], {"claude": [], "codex": [limits.limit("5h", 10)]})
            self.assertIs(checker.summary(), result)
            self.assertIs(checker.summary(refresh=True), result)
            self.assertEqual(claude.call_count, 1)


if __name__ == "__main__":
    unittest.main()
