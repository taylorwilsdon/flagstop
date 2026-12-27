import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flagstop import launch, unfinished
from flagstop.server import Flagstop

SID = "00000000-0000-4000-8000-00000000000{}"
CLOSED = "2099-01-01T00:00:00Z"


def pull(number=7, **changes):
    node = dict(number=number, title="Topic", state="OPEN", isDraft=False, updatedAt="2026-01-01T00:00:00Z",
                closedAt=None, headRefName="topic", headRefOid="f" * 40,
                headRepository={"nameWithOwner": "org/demo"}, repository={"nameWithOwner": "org/demo"})
    return dict(node, **changes)


class UnfinishedTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / "demo"
        self.root.mkdir()
        self.known = {}
        for target, value in {"flagstop.sessions.CLAUDE": self.base / "claude",
                              "flagstop.unfinished.git_info.GH": "gh"}.items():
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("flagstop.unfinished.pulls", side_effect=lambda repo, numbers: self.known)
        self.pulls = patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init", "-b", "main")
        self.git("remote", "add", "origin", "git@github.com:org/demo.git")
        self.commit("first")
        self.git("update-ref", "refs/remotes/origin/main", "main")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "core.hooksPath=/dev/null", "-c",
                               "user.name=Demo", "-c", "user.email=demo@example.invalid", "-c",
                               "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout

    def commit(self, name):
        (self.root / name).write_text(name)
        self.git("add", name)
        self.git("commit", "-m", name)

    def topic(self):
        self.git("checkout", "-b", "topic")
        self.commit("second")

    def session(self, number=1, branch="topic", cwd=None, extra=(), entrypoint="cli"):
        cwd = str(cwd or self.root)
        folder = self.base / "claude/projects" / re.sub(r"[^a-zA-Z0-9]", "-", cwd)
        folder.mkdir(parents=True, exist_ok=True)
        common = dict(cwd=cwd, gitBranch=branch, entrypoint=entrypoint, timestamp="2026-12-01T00:00:00Z")
        records = [dict(common, type="user", message=dict(content="Do it")),
                   dict(common, type="assistant", message=dict(content=[dict(type="text", text="Shall I?")])),
                   dict(type="ai-title", aiTitle=f"Session {number}"), *extra]
        path = folder / (SID.format(number) + ".jsonl")
        path.write_text("".join(json.dumps(record) + "\n" for record in records))
        return SID.format(number)

    def items(self, live=()):
        return unfinished.Unfinished().summary(live)["items"]

    def test_branch_and_its_changes_are_one_item_with_a_session(self):
        self.topic()
        (self.root / "second").write_text("edited")
        sid = self.session()
        item, = self.items()
        self.assertEqual((item["kind"], item["title"]), ("branch", "topic"))
        self.assertEqual(item["evidence"], ["1 commit not found on any remote", "1 uncommitted file: second"])
        self.assertEqual([s["sid"] for s in item["sessions"]], [sid])
        self.assertFalse(item["live"])
        self.assertTrue(self.items({sid})[0]["live"])

    def test_landed_work_is_left_out(self):
        self.topic()
        self.session()
        self.git("checkout", "main")
        self.commit("other")
        self.git("cherry-pick", "topic")
        self.git("update-ref", "refs/remotes/origin/main", "main")
        self.assertEqual(self.items(), [])

    def test_open_pull_absorbs_its_branch(self):
        self.topic()
        self.session()
        self.known = {("org/demo", 7): pull()}
        item, = self.items()
        self.assertEqual((item["kind"], item["ref"]), ("pull", "org/demo#7"))
        self.assertEqual(item["evidence"], ["Open pull request", "Local commits differ from the pull request"])

    def test_closed_pull_settles_only_earlier_work(self):
        self.topic()
        self.session()
        self.known = {("org/demo", 7): pull(state="MERGED", closedAt=CLOSED)}
        self.assertEqual(self.items(), [])
        (self.root / "second").write_text("edited")
        self.assertEqual(len(self.items()), 1)
        self.git("checkout", "--", "second")
        self.known = {("org/demo", 7): pull(state="MERGED", closedAt="2020-01-01T00:00:00Z")}
        self.assertEqual(self.items()[0]["kind"], "branch")

    def test_fork_pull_from_main_does_not_hide_local_main(self):
        self.session(branch="main")
        (self.root / "first").write_text("edited")
        self.known = {("org/demo", 7): pull(state="MERGED", closedAt=CLOSED, headRefName="main",
                                            headRefOid=self.git("rev-parse", "main").strip())}
        self.assertEqual(self.items()[0]["title"], "main")

    def test_linked_pull_needs_no_branch_and_failures_are_reported(self):
        link = dict(type="pr-link", prRepository="org/demo", prNumber=9)
        self.session(branch="main", extra=[link])
        self.known = {("org/demo", 9): pull(9)}
        self.assertEqual(self.items()[0]["ref"], "org/demo#9")
        self.pulls.assert_called_with("org/demo", {9})
        self.pulls.side_effect = subprocess.TimeoutExpired("gh", 6)
        self.assertEqual(unfinished.Unfinished().summary()["notice"], "unavailable")

    def test_review_is_cached_until_the_conversation_changes(self):
        self.session(1, "main")
        live = self.session(2, "main")
        self.session(3, "main", entrypoint="sdk-cli")
        work = unfinished.Unfinished()
        self.assertEqual(work.summary({live})["pending"], 1)
        with patch("flagstop.unfinished.ask", return_value={0: dict(why="Unanswered", next="Answer")}) as ask:
            result = work.review({live})
            work.review({live})
        ask.assert_called_once()
        self.assertEqual(result["pending"], 0)
        self.assertEqual([(i["kind"], i["next"]) for i in result["items"]], [("chat", "Answer")])
        self.session(1, "main", extra=[dict(type="ai-title", aiTitle="Longer title")])
        work.checked = float("-inf")
        result = work.summary({live})
        self.assertEqual((result["pending"], result["items"]), (1, []))

    def test_failed_batch_keeps_the_others(self):
        for number in range(3):
            self.session(number, "main")
        work = unfinished.Unfinished()

        def ask(threads, known):
            if threads[0]["title"] == "Session 1":
                raise ValueError("No")
            return {}

        with patch("flagstop.unfinished.BATCH", 1), patch("flagstop.unfinished.ask", side_effect=ask):
            with self.assertRaises(ValueError):
                work.review()
        self.assertEqual(work.summary()["pending"], 1)

    def test_ask_disables_tools_and_keeps_text_out_of_arguments(self):
        thread = dict(title="Secret title", prompt="", reply="", pulls=set())
        reply = json.dumps(dict(structured_output=dict(unfinished=[dict(id=0, why="w", next="n")])))
        with patch("flagstop.unfinished.shutil.which", return_value="/bin/claude"), \
                patch("flagstop.unfinished.subprocess.run", return_value=subprocess.CompletedProcess([], 0, reply)) as run:
            self.assertEqual(unfinished.ask([thread], {}), {0: dict(why="w", next="n")})
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertIn("--no-session-persistence", command)
        self.assertNotIn("Secret title", " ".join(command))
        self.assertIn("Secret title", run.call_args.kwargs["input"])

    @patch("flagstop.server.iterm", return_value={"tty": "/dev/ttys009"})
    @patch("flagstop.server.discover", return_value=[])
    def test_resume_uses_the_recorded_directory_and_rejects_others(self, discover, bridge):
        sid = self.session()
        app = Flagstop()
        app.unfinished.summary()
        app.launch(dict(resume=sid, cwd="/elsewhere"))
        bridge.assert_called_once_with(action="launch",
                                       command=f"cd -- {self.root} && claude --resume {sid}")
        for bad in (SID.format(5), "x; rm", 5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                app.launch(dict(resume=bad))
        discover.return_value = [dict(id="claude-1-" + sid, sid=sid, tty="/dev/ttys001", messages=[],
                                      updated=0, cwd="/tmp", status="idle")]
        with self.assertRaisesRegex(ValueError, "already open"):
            app.launch(dict(resume=sid))
        with self.assertRaises(ValueError):
            launch.command("codex", "/tmp", resume=sid)


if __name__ == "__main__":
    unittest.main()
