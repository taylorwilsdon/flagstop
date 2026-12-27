"""Normalize local usage snapshots. Only display fields leave this module."""
from __future__ import annotations

import json
import re
from contextlib import suppress
from datetime import datetime
from functools import lru_cache
from pathlib import Path

PLANS = Path(__file__).resolve().parents[1] / "plans.json"
MAX_COUNT = 2**53 - 1  # exact integers in the browser


def count(value):
    return type(value) is int and 0 <= value <= MAX_COUNT


def tokens(inputs, outputs, read=0, write=0):
    # Claude and agy report uncached input separately. Codex includes cache in input.
    if not all(map(count, (inputs, outputs, read, write))):
        return {}
    inputs += read + write
    return dict(total=inputs + outputs, input=inputs, output=outputs, cached=read, written=write)


def combine(entries):
    totals = {}
    for entry in entries:
        for key, value in entry.items():
            totals[key] = totals.get(key, 0) + value
    return totals


def codex_tokens(data):
    if not isinstance(data, dict):
        return {}
    result = tokens(data.get("input_tokens"), data.get("output_tokens"))
    if count(data.get("total_tokens")):
        result["total"] = data["total_tokens"]
    for key, field in (("cached", "cached_input_tokens"), ("written", "cache_write_input_tokens")):
        if "input" in result and count(data.get(field)):
            result[key] = data[field]
    return result


def claude_response(record):
    """Return an assistant response's ID, if known, and its token counts."""
    msg = record.get("message")
    if not isinstance(msg, dict) or msg.get("model") == "<synthetic>":
        return None, {}
    data = msg.get("usage")
    if not isinstance(data, dict):
        return None, {}
    key = msg.get("id") or record.get("requestId")
    return (key if isinstance(key, str) else None,
            tokens(data.get("input_tokens"), data.get("output_tokens"),
                   data.get("cache_read_input_tokens", 0), data.get("cache_creation_input_tokens", 0)))


def window(minutes, percent, reset):
    if (count(minutes) and minutes and type(percent) in (int, float) and 0 <= percent <= 100
            and count(reset) and reset):
        return dict(minutes=minutes, percent=percent, reset=reset)


def codex_plan(limits):
    if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
        return {}
    result = {}
    plan = limits.get("plan_type")
    if isinstance(plan, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", plan) and plan != "unknown":
        result["plan"] = plan.replace("_", " ").title()
    for key in ("primary", "secondary"):
        data = limits.get(key)
        if isinstance(data, dict) and count(data.get("resets_at")):
            item = window(data.get("window_minutes"), data.get("used_percent"), data["resets_at"] * 1000)
            if item:
                result.setdefault("windows", []).append(item)
    return result


class ClaudeUsage:
    def __init__(self):
        self.owner = None
        self.snapshot = {}
        self.responses = {}

    def add(self, record):
        kind = record.get("type")
        if kind == "session-owner":
            self.owner = (record.get("accountUuid"), record.get("organizationUuid"))
        elif kind == "cost-state":
            models = record.get("modelUsage")
            if not isinstance(models, dict) or not models:
                return
            entries = [tokens(m.get("inputTokens"), m.get("outputTokens"),
                              m.get("cacheReadInputTokens", 0), m.get("cacheCreationInputTokens", 0))
                       for m in models.values() if isinstance(m, dict)]
            if len(entries) == len(models) and all(entries):
                self.snapshot = combine(entries)
                self.responses.clear()
        elif kind == "assistant":
            key, entry = claude_response(record)
            if entry:
                # Text, thinking and tool blocks can all repeat the same request.
                self.responses[key or len(self.responses)] = entry

    def totals(self):
        return combine([self.snapshot, *self.responses.values()])


@lru_cache(maxsize=1)
def claude_account(path, modified):
    # Cache only identifiers for matching and public usage fields, never the config.
    with path.open("rb") as f:
        config = json.loads(f.read(4 * 1024 * 1024))
    account = config["oauthAccount"]
    owner = (account["accountUuid"], account["organizationUuid"])
    result = {}
    kind = account.get("organizationType")
    plan = {"claude_pro": "Pro", "claude_max": "Max", "claude_team": "Team",
            "claude_enterprise": "Enterprise"}.get(kind)
    if plan == "Max":
        tier = account.get("userRateLimitTier") or account.get("organizationRateLimitTier")
        if isinstance(tier, str) and re.fullmatch(r"(?:default_)?claude_max_\d+x", tier):
            plan += " " + tier.split("_")[-1]
    if plan:
        result["plan"] = plan
    cache = config.get("cachedUsageUtilization")
    if isinstance(cache, dict) and cache.get("accountUuid") == owner[0]:
        for key, minutes in (("five_hour", 300), ("seven_day", 10080)):
            with suppress(KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError):
                data = cache["utilization"][key]
                reset = datetime.fromisoformat(data["resets_at"].replace("Z", "+00:00"))
                item = window(minutes, data["utilization"], int(reset.timestamp() * 1000))
                if item:
                    result.setdefault("windows", []).append(item)
        if result.get("windows") and count(cache.get("fetchedAtMs")):
            result["asOf"] = cache["fetchedAtMs"]
    return owner, result


def claude_plan(path, owner):
    if owner and all(isinstance(v, str) and v for v in owner):
        with suppress(OSError, ValueError, TypeError, KeyError, AttributeError):
            account, result = claude_account(path, path.stat().st_mtime_ns)
            if owner == account:
                return result
    return {}


def local_plans():
    with suppress(OSError, ValueError, TypeError, AttributeError):
        with PLANS.open("rb") as f:
            data = json.loads(f.read(4096))
        return {key: value.strip() for key, value in data.items()
                if isinstance(value, str) and 0 < len(value.strip()) <= 40}
    return {}


def finish(session, plans):
    usage = session.setdefault("usage", {})
    if not session["sid"]:
        return
    if not usage.get("plan") and session["agent"] in plans:
        usage.update(plan=plans[session["agent"]], configured=True)
    if "total" not in usage and session["messages"]:
        chars = sum(len(m["text"]) for m in session["messages"] if m.get("role") != "tool")
        if chars:
            usage.update(total=(chars + 3) // 4, source="text")
