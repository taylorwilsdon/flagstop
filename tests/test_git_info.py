import json
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from flagstop import git_info as git
from flagstop.server import Flagstop


SHA = "a" * 40
PR = dict(id="PR_sample", number=42, title="Test", headRefName="topic", headRefOid=SHA,
          headRepository={"nameWithOwner": "org/demo"}, baseRefName="main", isDraft=False,
          mergeStateStatus="CLEAN", isMergeQueueEnabled=False)
LOCAL = dict(repo="org/demo", trees=[
    dict(path="/example", head=SHA, branch="main", linked=False),
    dict(path="/second", head=SHA, branch="topic", linked=True),
])


def repository(*prs, **changes):
    repo = dict(nameWithOwner="org/demo", viewerPermission="WRITE", squashMergeAllowed=True,
                mergeCommitAllowed=True, rebaseMergeAllowed=False,
                pullRequests=dict(nodes=prs, pageInfo={"hasNextPage": False}))
    return dict(repo, **changes)


class CheckoutTest(unittest.TestCase):
    def test_worktrees_from_subdirectory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            primary, linked = root / "primary", root / "linked tree"
            primary.mkdir()

            def run(*args):
                subprocess.run(["git", "-C", str(primary), "-c", "core.hooksPath=/dev/null",
                                "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                                "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

            self.assertIsNone(git.checkout(str(root)))
            run("init", "-b", "main")
            self.assertEqual(git.checkout(str(primary))["trees"][0]["head"], "")
            run("remote", "add", "origin", "git@github.com:org/demo.git")
            run("commit", "--allow-empty", "-m", "demo")
            run("worktree", "add", "-b", "topic/one", str(linked))
            (linked / "sub").mkdir()
            run("worktree", "lock", str(linked))
            info = git.checkout(str(linked / "sub"))
            self.assertEqual(info["repo"], "org/demo")
            current, other = info["trees"]
            self.assertTrue(current["linked"] and current["locked"])
            self.assertEqual(current["branch"], "topic/one")
            self.assertFalse(other["linked"])
            self.assertEqual(other["branch"], "main")
            run("worktree", "add", "--detach", str(root / "detached"))
            self.assertEqual(git.checkout(str(root / "detached"))["trees"][0]["branch"], "")

    def test_remote_validation(self):
        for url in ["https://github.com/org/demo.git", "ssh://git@github.com/org/demo"]:
            self.assertEqual(git.origin(url), "org/demo")
        for url in ["https://github.com.evil/org/demo", "https://user@github.com/org/demo",
                    "https://github.com/org/demo?foo", "git@github.com:org/..", "file:///repo"]:
            self.assertIsNone(git.origin(url))

    @patch("flagstop.git_info.pulls", return_value=({}, ""))
    @patch("flagstop.git_info.checkout", return_value=LOCAL)
    def test_share_remote_cache_and_retire_old_directories(self, checkout, pulls):
        cache = git.Git()
        self.addCleanup(cache.workers.shutdown)
        dirs = ["/example", "/second", "/example"]
        for _ in range(3):
            cache.views(dirs)
            for _, _, task in list(cache.cache.values()):
                if task:
                    task.result(timeout=2)
        self.assertEqual(checkout.call_count, 2)
        pulls.assert_called_once_with("org/demo")
        cache.views([])
        self.assertFalse(cache.cache)


@patch("flagstop.git_info.GH", "gh")
class PullTest(unittest.TestCase):
    @patch("flagstop.git_info.github")
    def test_exact_head_and_parent_matches(self, api):
        unrelated = dict(PR, headRepository={"nameWithOwner": "other/demo"})
        parent = repository(dict(PR, number=7), nameWithOwner="up/demo")
        api.return_value = dict(repository=repository(PR, unrelated, dict(PR, headRepository=None),
                                                       parent=parent))
        first, second = git.describe(LOCAL, git.pulls("org/demo"))["trees"]
        self.assertEqual(first["pulls"], [])
        self.assertEqual([(p["repo"], p["number"]) for p in second["pulls"]],
                         [("org/demo", 42), ("up/demo", 7)])

    @patch("flagstop.git_info.github")
    def test_blocked_states_still_link(self, api):
        for changes in [dict(isDraft=True), dict(headRefOid="b"*40), dict(mergeStateStatus="DIRTY"),
                        dict(mergeStateStatus="UNKNOWN"), dict(isMergeQueueEnabled=True)]:
            api.return_value = dict(repository=repository(dict(PR, **changes)))
            pr = git.describe(LOCAL, git.pulls("org/demo"))["trees"][1]["pulls"][0]
            self.assertTrue(pr["reason"])
            self.assertFalse(pr["methods"])
            self.assertNotIn("revision", pr)
        api.return_value = dict(repository=repository(PR, viewerPermission="READ"))
        self.assertFalse(git.pulls("org/demo")[0]["topic"][0]["methods"])

    @patch("flagstop.git_info.subprocess.run")
    def test_timeout_never_retries_merge(self, run):
        run.side_effect = subprocess.TimeoutExpired("gh", 6)
        self.assertIn("error", git.merge(dict(id="PR_sample", head=SHA), "SQUASH"))
        run.assert_called_once()
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["variables"]["input"],
                         dict(pullRequestId="PR_sample", expectedHeadOid=SHA, mergeMethod="SQUASH"))
        self.assertIn("unavailable", git.pulls("org/demo")[1])


class MergeTest(unittest.TestCase):
    def setUp(self):
        def mock(name, **kwargs):
            patcher = patch(name, **kwargs)
            self.addCleanup(patcher.stop)
            return patcher.start()

        self.session = dict(id="agy-1", tty="tty", cwd="/example", status="idle", updated=0, messages=[])
        self.pane = dict(pane="pane", screen="")
        self.discover = mock("flagstop.server.discover", side_effect=lambda: [self.session.copy()])
        self.iterm = mock("flagstop.server.iterm", return_value={"terminals": {"tty": self.pane}})
        mock("flagstop.git_info.GH", new="gh")
        self.api = mock("flagstop.git_info.github", return_value=dict(repository=repository(PR)))
        self.local = mock("flagstop.git_info.checkout", return_value=deepcopy(LOCAL))
        self.app = Flagstop()
        self.info = git.describe(LOCAL, git.pulls("org/demo"))
        mock("flagstop.git_info.Git.views", return_value={"/example": self.info})
        data = self.app.view("")
        self.assertEqual(data["sessions"][0]["git"]["count"], 2)
        pr = data["detail"]["git"]["trees"][1]["pulls"][0]
        self.request = dict(id="agy-1", pane="pane", tty="tty", revision=pr["revision"], method="SQUASH")
        self.api.reset_mock()

    def test_merge_sibling_only_after_revalidation(self):
        self.api.side_effect = [dict(repository=repository(PR)),
                                dict(mergePullRequest=dict(pullRequest=dict(id="PR_sample", merged=True)))]
        self.assertTrue(self.app.merge(self.request)["ok"])
        self.api.assert_called_with(git.MERGE, input=dict(pullRequestId="PR_sample",
                                                         expectedHeadOid=SHA, mergeMethod="SQUASH"))
        self.assertTrue(all(call.kwargs["action"] == "scan" for call in self.iterm.call_args_list))

    def test_changed_or_closed_sessions(self):
        self.pane["pane"] = "new"
        self.rejected()
        self.discover.side_effect = lambda: []
        self.rejected()

    def test_stale_or_unavailable_target(self):
        for changes in [dict(headRefOid="b"*40), dict(baseRefName="other"), dict(isDraft=True)]:
            self.api.return_value = dict(repository=repository(dict(PR, **changes)))
            self.rejected()
        self.api.return_value = dict(repository=repository(PR))
        self.rejected(method="REBASE")
        self.rejected(revision="forged")
        self.local.return_value["trees"][1]["branch"] = "other"
        self.rejected()

    def rejected(self, **changes):
        self.app.view("")
        with self.assertRaises(ValueError):
            self.app.merge(dict(self.request, **changes))
        self.assertFalse(any(call.args[0] == git.MERGE for call in self.api.call_args_list))
