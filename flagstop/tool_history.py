"""Bounded, display-only call history shared by the transcript readers."""
import json
import re
from collections import OrderedDict


def arguments(value):
    if isinstance(value, str) and len(value) <= 16384:
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def filename(path):
    if isinstance(path, str):
        name = re.split(r"[/\\]", path.rstrip("/\\"))[-1]
        if re.fullmatch(r"[\w.() -]{1,96}", name):
            return name
    return ""


def command_label(cmd):
    # Omit arbitrary arguments, environment assignments and shell scripts.
    if isinstance(cmd, list) and all(isinstance(x, str) for x in cmd[:3]):
        first = filename(cmd[0]).lower().removesuffix(".exe")
        if len(cmd) >= 3 and first in ("zsh", "bash", "sh", "pwsh", "powershell", "cmd") and cmd[1].lower() in ("-c", "-lc", "-command", "/c"):
            cmd = cmd[2]
        else:
            cmd = " ".join(cmd[:3])
    if not isinstance(cmd, str):
        return ""
    words = cmd[:256].split()
    if not words or not re.fullmatch(r"[\w.:/\\-]+", words[0]):
        return ""
    program = filename(words[0])
    base = program.lower().removesuffix(".exe")
    if base in ("git", "npm", "cargo", "go", "uv", "bun", "yarn", "pnpm"):
        if len(words) > 1 and re.fullmatch(r"[a-z][a-z-]{0,24}", words[1]):
            return base + " " + words[1]
    if base in ("python", "python3") and words[1:2] == ["-m"] and len(words) > 2:
        return base + " -m " + filename(words[2])
    if base in ("cat", "ls", "head", "tail") and len(words) == 2:
        return (base + " " + filename(words[1].strip("'\""))).strip()
    return program


def target(name, args):
    if name in ("exec_command", "shell", "shell_command", "Bash", "run_command"):
        return command_label(args.get("cmd") or args.get("command") or args.get("CommandLine"))
    if name == "Skill":
        skill = args.get("skill")
        return skill if isinstance(skill, str) and re.fullmatch(r"[\w.:-]{1,128}", skill) else ""
    if name in ("Read", "Edit", "Write", "MultiEdit", "Grep", "Glob", "view_file", "view_image", "write_to_file"):
        return filename(args.get("file_path") or args.get("path") or args.get("TargetFile"))
    if name == "apply_patch":
        changes = args.get("changes")
        if isinstance(changes, list) and changes and isinstance(changes[0], dict):
            return filename(changes[0].get("path"))
        if isinstance(changes, dict) and changes:
            return filename(next(iter(changes)))
        patch = args.get("input")
        if isinstance(patch, str):
            match = re.search(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", patch[:2048], re.M)
            if match:
                return filename(match[1])
    return ""


def outcome(data, name):
    """Only interpret provider fields and known execution envelopes as outcomes."""
    status = data.get("status")
    status = status.lower() if isinstance(status, str) else ""
    if status in ("cancelled", "canceled", "interrupted", "declined", "aborted", "rejected"):
        return "cancelled", ""
    result = data.get("result")
    result = result if isinstance(result, dict) else {}
    ok = result.get("Ok", result)
    failed = (status in ("failed", "error", "errored") or data.get("success") is False
              or data.get("is_error") or data.get("error") or "Err" in result
              or (isinstance(ok, dict) and (ok.get("isError") or ok.get("is_error"))))
    code = data.get("exit_code", data.get("exitCode"))
    output = data.get("output") if name in ("exec_command", "shell_command", "shell", "write_stdin") else None
    if isinstance(output, str):
        header = output[:512].split("Output:", 1)[0]
        match = re.search(r"^(?:Process exited with code |Exit code: )(-?\d{1,6})\s*$", header, re.M)
        if match:
            code = int(match[1])
        elif output.startswith("{"):
            output = arguments(output)
    if isinstance(output, dict):
        meta = output.get("metadata")
        if isinstance(meta, dict):
            code = meta.get("exit_code", code)
    if type(code) is int and abs(code) < 1000000:
        return ("failed" if code or failed else "success"), "Exit " + str(code)
    if failed:
        return "failed", ""
    if name == "apply_patch" and isinstance(data.get("output"), str):
        patch = data["output"]
        if patch.startswith("Success. Updated the following files:"):
            return "success", ""
        if patch.startswith(("apply_patch verification failed:", "Failed to apply patch")):
            return "failed", "Patch rejected"
    if status in ("completed", "success", "succeeded", "done") or data.get("success") is True or "Ok" in result:
        for key, unit in (("numFiles", "file"), ("numLines", "line")):
            count = data.get(key)
            if type(count) is int and 0 <= count < 10000000:
                return "success", f"{count} {unit}" + ("" if count == 1 else "s")
        return "success", ""
    if status in ("in_progress", "inprogress", "running", "pending", "queued"):
        return "running", ""
    return "returned", ""


class ToolHistory:
    def __init__(self, newest_first=False):
        self.calls = OrderedDict()
        self.position = self.time = 0
        self.newest_first = newest_first

    def end_turn(self):
        for _, row in self.calls.values():
            if row["status"] == "running":
                row["status"] = "unknown"

    def record(self, key, name, detail="", result=None):
        # Never pair anonymous calls by name: two identical calls may run concurrently.
        if not isinstance(key, str) or not key or len(key) > 256:
            key = object()
        existing = self.calls.get(key)
        if existing is None:
            if not name:
                return
            row = dict(role="tool", text=name, time=self.time, target=detail,
                       status="unknown", result="")
            self.calls[key] = (self.position, row)
            if len(self.calls) > 120:
                if self.newest_first:
                    # agy planner and execution rows arrive in separate reverse scans.
                    del self.calls[min(self.calls, key=lambda k: self.calls[k][0])]
                else:
                    self.calls.popitem(last=False)
        else:
            _, row = existing
            if detail and not row["target"]:
                row["target"] = detail
        if result is not None:
            status, note = outcome(result, row["text"])
            # The generic output often follows a more informative completion event.
            if status == row["status"]:
                row["result"] = note or row["result"]
            elif row["status"] in ("unknown", "running", "returned") or status in ("failed", "cancelled"):
                row.update(status=status, result=note)

    def merge(self, messages, positions=None):
        # Keep the text budget independent of tool traffic. At the same position a
        # JSONL call precedes the next message, while an agy planner writes text first.
        positions = positions if positions is not None else range(len(messages))
        text = list(zip(positions[-60:], messages[-60:]))
        calls = list(self.calls.values())
        entries = (text + calls) if self.newest_first else (calls + text)
        start = text[0][0] if len(messages) > 60 else -1
        return [row for pos, row in sorted(entries, key=lambda pair: pair[0]) if pos >= start]
