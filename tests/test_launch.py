import shlex
import tempfile
import time
import unittest
from unittest.mock import patch

from flagstop import launch
from flagstop.server import Flagstop

CATALOG = {"models": [launch.model("big", efforts=["low", "high"]), launch.model("fixed")],
           "efforts": ["low"]}


@patch("flagstop.launch.choices", return_value=CATALOG)
class CommandTest(unittest.TestCase):
    def test_defaults_pass_no_flags(self, _):
        self.assertEqual(launch.command("claude", "/tmp"), "cd -- /tmp && claude")

    def test_choices_become_flags(self, _):
        self.assertEqual(launch.command("claude", "/tmp", "big", "high"),
                         "cd -- /tmp && claude --model big --effort high")
        self.assertEqual(launch.command("codex", "/tmp", "", "low"),
                         "cd -- /tmp && codex -c model_reasoning_effort=low")

    def test_directory_is_quoted(self, _):
        with tempfile.TemporaryDirectory(prefix="it's $(x); ") as path:
            self.assertEqual(shlex.split(launch.command("agy", path))[2], path)

    def test_rejects_unlisted_values(self, _):
        for args in [("sh", "/tmp"), ("claude", "relative"), ("claude", "/missing"),
                     ("claude", "/tmp\n"), ("claude", None), ("claude", "/tmp", "other"),
                     ("claude", "/tmp", "", "high"), ("claude", "/tmp", "fixed", "low")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                launch.command(*args)

    @patch("flagstop.server.iterm", return_value={"tty": "/dev/ttys009"})
    def test_launch_sends_the_command(self, bridge, _):
        result = Flagstop().launch(dict(agent="claude", cwd="/tmp", model="", effort=""))
        self.assertEqual(result["tty"], "/dev/ttys009")
        bridge.assert_called_once_with(action="launch", command="cd -- /tmp && claude")

    @patch("flagstop.server.iterm", return_value={"tty": "/dev/ttys010", "terminal": "Terminal"})
    def test_launch_validates_terminal_choice(self, bridge, _):
        result = Flagstop().launch(dict(agent="claude", cwd="/tmp", terminal="terminal"))
        self.assertEqual(result["terminal"], "Terminal")
        bridge.assert_called_once_with(action="launch", command="cd -- /tmp && claude", terminal="terminal")
        with self.assertRaises(ValueError):
            Flagstop().launch(dict(agent="claude", cwd="/tmp", terminal="bogus"))


class DirectoryTest(unittest.TestCase):
    def test_ranked_by_days_then_recency(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as frequent, tempfile.TemporaryDirectory() as latest:
            records = [(latest, now), (frequent, now - 86400), (frequent, now - 2 * 86400),
                       ("/missing", now), (None, now)]
            with patch("flagstop.launch.claude_history", return_value=records), \
                    patch("flagstop.launch.codex_history", side_effect=OSError), \
                    patch("flagstop.launch.agy_history", return_value=[("/tmp", now - 90 * 86400)]):
                self.assertEqual(launch.recent_directories(), [frequent, latest])


class FollowTest(unittest.TestCase):
    @patch("flagstop.server.iterm", return_value={})
    @patch("flagstop.server.discover")
    def test_selection_follows_a_new_conversation_id(self, discover, _):
        discover.return_value = [dict(id="codex-7-abc", tty="/dev/ttys001", messages=[], updated=0,
                                      cwd="/tmp", status="idle")]
        app = Flagstop()
        self.assertEqual(app.view("codex-7-")["detail"]["id"], "codex-7-abc")
        self.assertIsNone(app.view("codex-8-")["detail"])


if __name__ == "__main__":
    unittest.main()
