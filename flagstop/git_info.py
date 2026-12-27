"""Read local checkouts and GitHub PRs without blocking session or terminal polling."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError)
SLUG = r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+"
_GH_EXTRA = [r"C:\Program Files\GitHub CLI"] if os.name == "nt" else ["/opt/homebrew/bin", "/usr/local/bin"]
GH = shutil.which("gh", path=os.pathsep.join([os.environ.get("PATH", ""), *_GH_EXTRA]))
METHODS = {"MERGE": "mergeCommitAllowed", "SQUASH": "squashMergeAllowed", "REBASE": "rebaseMergeAllowed"}
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW") else {}


def origin(url):
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                         f"({SLUG})/?", url, re.I | re.ASCII)
    if match:
        name = match[1].removesuffix(".git")
        if name.split("/")[1].strip("."):
            return name


def run(cwd, *args, timeout=2):
    return subprocess.run(["git", "--no-optional-locks", "-C", cwd, *args],
                          capture_output=True, timeout=timeout, check=True, **_NO_WINDOW).stdout.decode(errors="replace")


def shorten(path):
    home = str(Path.home())
    if os.name == "nt":
        norm_p = path.replace("\\", "/")
        norm_h = home.replace("\\", "/").rstrip("/")
        if norm_p.lower() == norm_h.lower():
            return "~"
        if norm_p.lower().startswith(norm_h.lower() + "/"):
            return "~" + norm_p[len(norm_h):]
        return path
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def checkout(cwd):
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return None

    try:
        root = run(cwd, "rev-parse", "--show-toplevel").strip("\r\n")
        records = run(cwd, "worktree", "list", "--porcelain", "-z").split("\0\0")
        trees = []
        for index, record in enumerate(records):
            fields = {k: v for k, _, v in (line.partition(" ") for line in record.split("\0"))}
            if "HEAD" not in fields or "prunable" in fields:
                continue
            path = fields["worktree"]
            if not os.path.isdir(path):
                continue
            head = fields["HEAD"]
            trees.append(dict(path=path, linked=index != 0, locked="locked" in fields,
                              branch=fields.get("branch", "").removeprefix("refs/heads/"),
                              head=head if head.strip("0") else ""))
        trees.sort(key=lambda tree: not _same_path(tree["path"], root))
        if not trees or not _same_path(trees[0]["path"], root):
            return None
        try:
            repo = origin(run(cwd, "remote", "get-url", "origin").strip("\r\n"))
        except ERRORS:
            repo = None
        return dict(repo=repo, trees=trees)
    except ERRORS:
        return None


# One bounded query per origin, including PRs from a fork to its parent. Never send
# working directories, local branch names or unpushed commits to GitHub.
PULLS = """
query($owner:String!, $name:String!) {
  repository(owner:$owner, name:$name) { ...Pulls parent { ...Pulls } }
}
fragment Pulls on Repository {
  nameWithOwner viewerPermission mergeCommitAllowed squashMergeAllowed rebaseMergeAllowed
  pullRequests(first:100, states:[OPEN], orderBy:{field:UPDATED_AT, direction:DESC}) {
    pageInfo { hasNextPage }
    nodes {
      id number title headRefName headRefOid headRepository { nameWithOwner }
      baseRefName isDraft mergeStateStatus isMergeQueueEnabled
    }
  }
}
"""
MERGE = """
mutation($input:MergePullRequestInput!) {
  mergePullRequest(input:$input) { pullRequest { id merged } }
}
"""


def github(query, **variables):
    result = subprocess.run([GH, "api", "graphql", "--hostname", "github.com", "--method", "POST",
                             "--input", "-"], input=json.dumps(dict(query=query, variables=variables)).encode(),
                            env=dict(os.environ, GH_PROMPT_DISABLED="1"), timeout=6,
                            capture_output=True, check=True, **_NO_WINDOW)
    response = json.loads(result.stdout)
    if response.get("errors"):
        raise ValueError()
    return response["data"]


def pulls(repo):
    if not GH:
        return {}, "missing"
    try:
        owner, name = repo.split("/")
        source = github(PULLS, owner=owner, name=name)["repository"]
        if source["nameWithOwner"].lower() != repo.lower():
            raise ValueError()
        branches, notice = {}, ""
        for target in (source, source.get("parent")):
            if not target:
                continue
            slug = target["nameWithOwner"]
            if not re.fullmatch(SLUG, slug):
                raise ValueError()
            methods = [key for key, field in METHODS.items() if target[field] is True]
            if target["viewerPermission"] not in ("ADMIN", "MAINTAIN", "WRITE"):
                methods = []
            listing = target["pullRequests"]
            if listing["pageInfo"]["hasNextPage"]:
                notice = "partial"
            for pr in listing["nodes"]:
                head = pr.get("headRepository")
                if not head or head["nameWithOwner"].lower() != repo.lower():
                    continue
                status = pr["mergeStateStatus"]
                reason = {"CLEAN": "", "DIRTY": "Conflicts", "BEHIND": "Behind base",
                          "BLOCKED": "Blocked", "UNSTABLE": "Check CI"}.get(status, "Checking")
                if pr["isDraft"]:
                    reason = "Draft"
                elif pr["isMergeQueueEnabled"]:
                    reason = "Merge queue"
                elif not methods:
                    reason = reason or "Read only"
                branches.setdefault(pr["headRefName"], []).append(dict(
                    id=pr["id"], number=int(pr["number"]), title=pr["title"], repo=slug,
                    base=pr["baseRefName"], head=pr["headRefOid"], reason=reason,
                    methods=[] if reason else methods))
        return branches, notice
    except ERRORS:
        return {}, "unavailable"


def describe(local, remote):
    branches, notice = remote
    trees = []
    for tree in local["trees"]:
        prs = []
        for pr in branches.get(tree["branch"], []):
            item = pr.copy()
            if pr["head"] != tree["head"]:
                item.update(methods=[], reason="HEAD differs")
            if item["methods"]:
                identity = [local["repo"], local["trees"][0]["path"], tree, item]
                item["revision"] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            prs.append(item)
        trees.append(dict(tree, path=shorten(tree["path"]), pulls=prs))
    return dict(repo=local["repo"], trees=trees, notice=notice)


def candidate(info, revision, method):
    if info and revision and method in METHODS:
        for tree in info["trees"]:
            for pr in tree["pulls"]:
                if pr.get("revision") == revision and method in pr["methods"]:
                    return pr
    raise ValueError("The worktree or pull request changed. Refresh and review it again.")


def merge(pr, method):
    try:
        data = github(MERGE, input=dict(pullRequestId=pr["id"], expectedHeadOid=pr["head"],
                                        mergeMethod=method))
        result = data["mergePullRequest"]["pullRequest"]
        if result["id"] == pr["id"] and result["merged"] is True:
            return {"ok": True}
    except ERRORS:
        pass
    return {"error": "Merge unconfirmed. Check the PR on GitHub before retrying."}


class Git:
    """Only the session view consumes completed futures, under Flagstop's lock."""
    def __init__(self):
        self.workers = ThreadPoolExecutor(max_workers=3)
        self.cache = {}

    def invalidate(self, repo):
        self.cache.pop((pulls, repo), None)
        for key, (value, _, _) in list(self.cache.items()):
            if key[0] == checkout and value and value["repo"] == repo:
                self.cache.pop(key)

    def read(self, fn, key, ttl, default=None):
        now = time.monotonic()
        value, expiry, task = self.cache.get((fn, key), (default, 0, None))
        if task and task.done():
            value, expiry, task = task.result(), now + ttl, None
        if not task and now >= expiry:
            task = self.workers.submit(fn, key)
        self.cache[fn, key] = value, expiry, task
        return value

    def views(self, directories, force=False):
        if force:
            for key, (value, _, task) in self.cache.items():
                self.cache[key] = value, 0, task
        result, active = {}, set()
        for cwd in set(directories):
            active.add((checkout, cwd))
            local = self.read(checkout, cwd, 8)
            if not local:
                continue
            repo = local["repo"]
            remote = ({}, "")
            if repo:
                active.add((pulls, repo))
                remote = self.read(pulls, repo, 60, ({}, "loading"))
            result[cwd] = describe(local, remote)
        for key in self.cache.keys() - active:
            self.cache.pop(key)
        return result

    def loading(self):
        return any(task and not expiry for _, expiry, task in self.cache.values())
