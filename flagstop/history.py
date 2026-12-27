"""Total recent token usage and rich analytics from every local transcript."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import defaultdict
from contextlib import suppress
from datetime import datetime, timedelta
from itertools import chain
from pathlib import Path

from . import pricing, sessions, usage

PERIODS = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
RETAIN = max(PERIODS.values())
STATS_PERIODS = (*PERIODS, "90d", "all")
MAX_DAILY_BUCKETS = 90
AGENTS = ("claude", "codex", "agy")
READ_ERRORS = (*sessions.READ_ERRORS, OverflowError)
ACTIVE_GAP_SECONDS = 15 * 60


class Log:
    """Usage events from one transcript. JSONL files are only read as they grow."""

    def __init__(self):
        self.stamp = None
        self.offset = 0
        self.events = {}
        self.model = ""
        self.total = None
        self.cwd = ""
        self.subagent = False

    def add(self, key, at, model, counts, model_id=""):
        if "input" in counts:
            model = model if isinstance(model, str) and model else "unknown"
            price = pricing.breakdown(model_id or model, counts)
            # Priced per request, because long prompts can cost more.
            self.events[key] = at, model, counts if price is None else dict(counts, **price)


def claude_record(log, record, path):
    cwd = record.get("cwd")
    if isinstance(cwd, str) and cwd:
        log.cwd = cwd
    if "subagents" in path.parts:
        log.subagent = True
    if record.get("type") == "assistant":
        key, counts = usage.claude_response(record)
        if counts:
            # One-hour cache writes cost more than the default five minutes.
            writes = record["message"]["usage"].get("cache_creation") or {}
            hour = writes.get("ephemeral_1h_input_tokens")
            if usage.count(hour):
                counts["written_1h"] = min(hour, counts["written"])
        # Response IDs are global, so history copied by a resumed session counts once.
        log.add(key or (path.stem, log.offset), sessions.timestamp(record["timestamp"]),
                record["message"].get("model"), counts)


def codex_record(log, record, path):
    payload, sid = record.get("payload"), path.stem[-36:]
    if not isinstance(payload, dict):
        return
    kind = record.get("type")
    if kind == "session_meta":
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd:
            log.cwd = cwd
        if payload.get("thread_source", "user") != "user" or isinstance(payload.get("source"), dict):
            log.subagent = True
    elif kind == "turn_context":
        log.model = payload.get("model", log.model)
    elif payload.get("type") == "token_count" and payload.get("thread_id", sid) == sid:
        info = payload["info"]
        total = info["total_token_usage"]["total_tokens"]
        # Rate limit updates repeat the previous request.
        if total != log.total:
            log.total = total
            log.add((sid, log.offset), sessions.timestamp(record["timestamp"]), log.model,
                    usage.codex_tokens(info["last_token_usage"]))


def read_lines(log, path, markers, parse):
    with path.open("rb") as f:
        if f.seek(0, 2) < log.offset:
            log.__init__()
        f.seek(log.offset)
        for line in f:
            if not line.endswith(b"\n"):
                break
            log.offset += len(line)
            # Most lines are conversation content. Skip them without decoding.
            if any(marker in line for marker in markers):
                with suppress(*READ_ERRORS):
                    parse(log, json.loads(line), path)


def read_claude(log, path):
    read_lines(log, path, (b'"usage"',), claude_record)


def read_codex(log, path):
    read_lines(log, path, (b'"token_count"', b'"turn_context"', b'"session_meta"'), codex_record)


def read_agy(log, path):
    with sessions.database(path) as db:
        # Requests carry no time of their own. Use the first step each one produced.
        steps = dict(db.execute("SELECT idx, metadata FROM steps WHERE length(metadata)<65536"))
        for index, data in db.execute("SELECT idx, data FROM gen_metadata WHERE length(data)<2000000"):
            with suppress(*READ_ERRORS, StopIteration):
                chat, model, counts = sessions.agy_generation(data)
                # Labels can omit the version that the price depends on.
                model_id = sessions.protobuf_field(chat, 19).decode(errors="replace")
                # Step indices are packed varints. A field key lets us decode the first.
                packed = sessions.protobuf_field(data, 2)
                step = next(sessions.protobuf_fields(b"\x08" + packed))[1]
                created = sessions.protobuf_field(steps[step], 1)
                seconds = dict(sessions.protobuf_fields(created))[1]
                log.add((path.stem, index), seconds * 1000, model, counts, model_id)


def transcripts():
    for path in sessions.CLAUDE.glob("projects/**/*.jsonl"):
        yield "claude", read_claude, path
    for path in chain(sessions.CODEX.glob("sessions/**/*.jsonl"),
                      sessions.CODEX.glob("archived_sessions/*.jsonl")):
        yield "codex", read_codex, path
    for path in sessions.AGY.glob("conversations/*.db"):
        yield "agy", read_agy, path


def file_stamp(path):
    stats = [path.stat()]
    # SQLite writes reach the WAL before the database file.
    with suppress(OSError):
        stats.append(Path(f"{path}-wal").stat())
    return max(s.st_mtime for s in stats), sum(s.st_size for s in stats)


def _display_path(cwd):
    if not cwd:
        return "", ""
    clean = cwd.rstrip("/\\") or cwd[:1]
    home = str(sessions.HOME)
    flags = re.I if os.name == "nt" else 0
    shown = re.sub(f"^{re.escape(home)}(?=[/\\\\]|$)", "~", clean, flags=flags)
    name = os.path.basename(clean) or shown
    return name, shown


def _empty_totals():
    return dict(
        total=0, input=0, output=0, cached=0, written=0, written_1h=0,
        cost=0.0, cost_input=0.0, cost_cached=0.0, cost_written=0.0,
        cost_output=0.0, cost_no_cache=0.0, requests=0, long_requests=0,
    )


def _add_counts(target, counts):
    target["total"] += counts.get("total", 0)
    target["input"] += counts.get("input", 0)
    target["output"] += counts.get("output", 0)
    target["cached"] += counts.get("cached", 0)
    target["written"] += counts.get("written", 0)
    target["written_1h"] += counts.get("written_1h", 0)
    target["requests"] += 1
    if "cost" in counts:
        target["cost"] += counts["cost"]
        target["cost_input"] += counts.get("cost_input", 0.0)
        target["cost_cached"] += counts.get("cost_cached", 0.0)
        target["cost_written"] += counts.get("cost_written", 0.0)
        target["cost_output"] += counts.get("cost_output", 0.0)
        target["cost_no_cache"] += counts.get("cost_no_cache", 0.0)
        target["long_requests"] += counts.get("long_context", 0)


def _active_minutes(timestamps):
    if not timestamps:
        return 0
    ordered = sorted(timestamps)
    seconds = 60.0
    for prev, curr in zip(ordered, ordered[1:]):
        gap = curr - prev
        if 0 < gap <= ACTIVE_GAP_SECONDS:
            seconds += gap
        elif gap > ACTIVE_GAP_SECONDS:
            seconds += 60.0
    return max(1, round(seconds / 60))


def _streaks(dates, today):
    if not dates:
        return 0, 0
    ordered = sorted(dates)
    longest = run = 1
    for prev, curr in zip(ordered, ordered[1:]):
        if (curr - prev).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1
    cursor = today if today in dates else today - timedelta(days=1)
    current = 0
    while cursor in dates:
        current += 1
        cursor -= timedelta(days=1)
    return current, longest


def _midnight(day):
    return datetime(day.year, day.month, day.day)


def _day_label(day, today):
    year = "" if day.year == today.year else " %Y"
    return day.strftime(f"%a, %b %d{year}").replace(" 0", " ")


def _buckets_for(period, now, first):
    """Split a period into chart buckets. Steps are days when a start date is returned, else seconds."""
    today = datetime.fromtimestamp(now).date()
    if period == "1h":
        step = 300
        start = now - 3600
        count = 12
        prev_start, prev_end = start - 3600, start
        items = []
        for i in range(count):
            t = start + i * step
            dt = datetime.fromtimestamp(t)
            items.append((t, dt.strftime("%H:%M"), dt.strftime("%I:%M %p").lstrip("0")))
        return start, now, prev_start, prev_end, step, None, items
    if period == "24h":
        step = 3600
        start = now - 86400
        count = 24
        prev_start, prev_end = start - 86400, start
        items = []
        for i in range(count):
            t = start + i * step
            dt = datetime.fromtimestamp(t)
            hour = dt.strftime("%I%p").lstrip("0").lower()
            full = dt.strftime("%b %d, %I:00 %p").replace(" 0", " ")
            items.append((t, hour, full))
        return start, now, prev_start, prev_end, step, None, items
    if period == "all":
        start_date = datetime.fromtimestamp(first).date()
        days = (today - start_date).days + 1
    else:
        days = int(period[:-1])
        start_date = today - timedelta(days=days - 1)
    step = 1 if days <= MAX_DAILY_BUCKETS else 7
    start_dt = _midnight(start_date)
    start = start_dt.timestamp()
    if period == "7d":
        prev_dt = start_dt - timedelta(days=7)
        prev_start, prev_end = prev_dt.timestamp(), start
    else:
        prev_start = prev_end = None
    items = []
    for i in range(0, days, step):
        d = start_date + timedelta(days=i)
        short = d.strftime("%a") if period == "7d" else d.strftime("%b %d").replace(" 0", " ")
        full = _day_label(d, today)
        items.append((_midnight(d).timestamp(), short, full if step == 1 else f"Week from {full}"))
    return start, now, prev_start, prev_end, step, start_date, items


class History:
    def __init__(self):
        self.lock = threading.Lock()
        self.logs = {}
        self._agy_ws_stamp = None
        self._agy_ws = {}

    def _refresh_agy_workspaces(self):
        path = sessions.AGY / "history.jsonl"
        try:
            stamp = file_stamp(path)
        except OSError:
            self._agy_ws_stamp = None
            self._agy_ws = {}
            return
        if stamp == self._agy_ws_stamp:
            return
        mapping = {}
        with suppress(*READ_ERRORS):
            for record in sessions.json_lines(path):
                ws = record.get("workspace")
                cid = (record.get("conversation_id") or record.get("conversationId")
                       or record.get("cascade_id") or record.get("id"))
                if isinstance(ws, str) and ws and isinstance(cid, str) and cid:
                    mapping[cid] = ws
        self._agy_ws = mapping
        self._agy_ws_stamp = stamp

    def scan(self):
        self._refresh_agy_workspaces()
        logs = {}
        for agent, read, path in transcripts():
            with suppress(*READ_ERRORS):
                stamp = file_stamp(path)
                _, log = logs[path] = self.logs.get(path) or (agent, Log())
                if log.stamp != stamp:
                    read(log, path)
                    log.stamp = stamp
                if agent == "agy" and not log.cwd:
                    ws = self._agy_ws.get(path.stem)
                    if ws:
                        log.cwd = ws
        self.logs = logs

    def _dedup_events(self):
        # Process subagent transcripts first so primary transcripts win duplicate response IDs.
        ordered = sorted(self.logs.items(), key=lambda item: (not item[1][1].subagent, str(item[0])))
        events = {}
        for path, (agent, log) in ordered:
            sid = f"{agent}:{path.stem}"
            for key, (at, model, counts) in log.events.items():
                events[(agent, key)] = (at, model, counts, sid, log.cwd, log.subagent)
        return events

    def summary(self):
        with self.lock:
            now = time.time()
            self.scan()
            events = self._dedup_events()
        rows = {}
        for (agent, _), (at, model, counts, _, _, _) in events.items():
            age = now - at / 1000
            if age <= RETAIN:
                row = rows.setdefault((agent, model), [{} for _ in PERIODS])
                for index, seconds in enumerate(PERIODS.values()):
                    if age <= seconds:
                        row[index] = usage.combine((row[index], counts))
        return dict(periods=list(PERIODS),
                    rows=[dict(agent=agent, model=model, counts=row) for (agent, model), row in rows.items()])

    def stats(self, period="30d", agent="", now=None):
        if period not in STATS_PERIODS:
            raise ValueError("Unsupported stats period.")
        if agent and agent not in AGENTS:
            raise ValueError("Unsupported agent filter.")
        with self.lock:
            now = time.time() if now is None else float(now)
            self.scan()
            events = self._dedup_events()

        start, end, prev_start, prev_end, step, start_date, bucket_defs = _buckets_for(
            period, now, min((at / 1000 for at, *_ in events.values()), default=now))
        today = datetime.fromtimestamp(now).date()
        # Streaks and daily records need at least 30 days, even when the period is shorter.
        window_date = min(start_date or today, today - timedelta(days=29))
        window_start = _midnight(window_date).timestamp()
        heatmap_period, heatmap_cutoff = (period, start) if start_date else ("30d", window_start)

        # Filter-pill totals across all agents for the active period.
        agent_pills = {a: dict(total=0, cost=0.0, requests=0, sessions=set()) for a in AGENTS}
        totals = _empty_totals()
        prev_totals = _empty_totals() if prev_start is not None else None
        buckets = [
            dict(
                start=int(ts * 1000),
                label=short,
                full=full,
                total=0, input=0, output=0, cached=0, written=0,
                cost=0.0, cost_no_cache=0.0, requests=0,
                sessions=set(),
                agents={a: dict(total=0, cost=0.0, requests=0) for a in AGENTS},
            )
            for ts, short, full in bucket_defs
        ]
        # 7 weekdays (Mon=0..Sun=6) x 24 hours: [tokens, cost, requests]
        heatmap = [[[0, 0.0, 0] for _ in range(24)] for _ in range(7)]
        models = {}
        projects = {}
        sessions_map = {}
        subagent_stats = dict(sessions=set(), total=0, cost=0.0, requests=0)
        timestamps = []
        active_dates = set()
        daily = defaultdict(lambda: dict(total=0, cost=0.0, requests=0, sessions=set()))
        max_context = None
        unpriced = set()

        for (ev_agent, _), (at, model, counts, sid, cwd, subagent) in events.items():
            at_s = at / 1000.0
            if at_s > now + 60 or at_s < window_start:
                continue

            # Populate agent pills for the selected period before applying agent filter.
            if start <= at_s <= end + 60:
                pill = agent_pills[ev_agent]
                pill["total"] += counts.get("total", 0)
                pill["cost"] += counts.get("cost", 0.0)
                pill["requests"] += 1
                pill["sessions"].add(sid)

            if agent and ev_agent != agent:
                continue

            ev_dt = datetime.fromtimestamp(at_s)
            ev_date = ev_dt.date()
            active_dates.add(ev_date)
            day_rec = daily[ev_date]
            day_rec["total"] += counts.get("total", 0)
            day_rec["cost"] += counts.get("cost", 0.0)
            day_rec["requests"] += 1
            day_rec["sessions"].add(sid)

            if at_s >= heatmap_cutoff:
                cell = heatmap[ev_dt.weekday()][ev_dt.hour]
                cell[0] += counts.get("total", 0)
                cell[1] += counts.get("cost", 0.0)
                cell[2] += 1

            if prev_totals is not None and prev_start <= at_s < prev_end:
                _add_counts(prev_totals, counts)

            if not (start <= at_s <= end + 60):
                continue

            _add_counts(totals, counts)
            timestamps.append(at_s)
            if "cost" not in counts:
                unpriced.add(model)

            # Bucket assignment
            if start_date is None:
                idx = int((at_s - start) // step)
            else:
                idx = (ev_date - start_date).days // step
            idx = max(0, min(len(buckets) - 1, idx))
            b = buckets[idx]
            b["total"] += counts.get("total", 0)
            b["input"] += counts.get("input", 0)
            b["output"] += counts.get("output", 0)
            b["cached"] += counts.get("cached", 0)
            b["written"] += counts.get("written", 0)
            b["cost"] += counts.get("cost", 0.0)
            b["cost_no_cache"] += counts.get("cost_no_cache", 0.0)
            b["requests"] += 1
            b["sessions"].add(sid)
            ba = b["agents"][ev_agent]
            ba["total"] += counts.get("total", 0)
            ba["cost"] += counts.get("cost", 0.0)
            ba["requests"] += 1

            # Model breakdown
            mkey = (ev_agent, model)
            m = models.get(mkey)
            if m is None:
                m = models[mkey] = dict(
                    agent=ev_agent, model=model, priced=False, max_input=0, sessions=set(),
                    **_empty_totals(),
                )
            _add_counts(m, counts)
            if "cost" in counts:
                m["priced"] = True
            inp = counts.get("input", 0)
            if inp > m["max_input"]:
                m["max_input"] = inp
            m["sessions"].add(sid)

            # Max single-request context
            if max_context is None or inp > max_context["tokens"]:
                max_context = dict(tokens=inp, agent=ev_agent, model=model, at=at)

            # Session tracking
            srec = sessions_map.get(sid)
            if srec is None:
                proj_name, proj_path = _display_path(cwd)
                srec = sessions_map[sid] = dict(
                    agent=ev_agent, model=model, project=proj_name, path=proj_path,
                    subagent=subagent, total=0, cost=0.0, requests=0,
                    first=at_s, last=at_s,
                )
            srec["total"] += counts.get("total", 0)
            srec["cost"] += counts.get("cost", 0.0)
            srec["requests"] += 1
            if at_s < srec["first"]:
                srec["first"] = at_s
            if at_s > srec["last"]:
                srec["last"] = at_s
            if not srec["project"] and cwd:
                srec["project"], srec["path"] = _display_path(cwd)
            if model and model != "unknown":
                srec["model"] = model

            if subagent:
                subagent_stats["sessions"].add(sid)
                subagent_stats["total"] += counts.get("total", 0)
                subagent_stats["cost"] += counts.get("cost", 0.0)
                subagent_stats["requests"] += 1

            # Project breakdown
            if cwd:
                proj_name, proj_path = _display_path(cwd)
                prec = projects.get(proj_path)
                if prec is None:
                    prec = projects[proj_path] = dict(
                        name=proj_name, path=proj_path, total=0, input=0, output=0, cached=0,
                        cost=0.0, cost_no_cache=0.0, requests=0, sessions=set(),
                        agents={a: 0 for a in AGENTS}, last=at,
                    )
                prec["total"] += counts.get("total", 0)
                prec["input"] += counts.get("input", 0)
                prec["output"] += counts.get("output", 0)
                prec["cached"] += counts.get("cached", 0)
                prec["cost"] += counts.get("cost", 0.0)
                prec["cost_no_cache"] += counts.get("cost_no_cache", 0.0)
                prec["requests"] += 1
                prec["sessions"].add(sid)
                prec["agents"][ev_agent] += counts.get("total", 0)
                if at > prec["last"]:
                    prec["last"] = at

        # Finalize buckets
        out_buckets = []
        for b in buckets:
            b["sessions"] = len(b["sessions"])
            out_buckets.append(b)

        # Finalize models
        out_models = []
        for m in models.values():
            m["sessions"] = len(m["sessions"])
            m["saved"] = m["cost_no_cache"] - m["cost"] if m["priced"] else 0.0
            out_models.append(m)
        out_models.sort(key=lambda m: (-m["total"], -m["cost"], m["model"]))

        # Finalize projects (top 12)
        out_projects = []
        for p in projects.values():
            p["sessions"] = len(p["sessions"])
            out_projects.append(p)
        out_projects.sort(key=lambda p: (-p["total"], -p["cost"], p["name"]))
        out_projects = out_projects[:12]

        # Highlights / records
        heaviest = None
        if sessions_map:
            top_s = max(sessions_map.values(), key=lambda s: (s["total"], s["cost"]))
            heaviest = dict(
                agent=top_s["agent"],
                model=top_s["model"],
                project=top_s["project"],
                tokens=top_s["total"],
                cost=top_s["cost"],
                requests=top_s["requests"],
                duration_min=max(1, round((top_s["last"] - top_s["first"]) / 60)),
                at=int(top_s["last"] * 1000),
            )

        busiest_day = None
        if daily:
            best_d, best_v = max(daily.items(), key=lambda item: (item[1]["total"], item[1]["cost"]))
            busiest_day = dict(
                date=best_d.isoformat(),
                label=_day_label(best_d, today),
                tokens=best_v["total"],
                cost=best_v["cost"],
                requests=best_v["requests"],
                sessions=len(best_v["sessions"]),
            )

        most_cached = None
        eligible = [m for m in out_models if m["input"] > 0 and m["requests"] >= 5]
        if not eligible:
            eligible = [m for m in out_models if m["input"] > 0]
        if eligible:
            best_m = max(eligible, key=lambda m: (m["cached"] / m["input"], m["cached"]))
            most_cached = dict(
                agent=best_m["agent"],
                model=best_m["model"],
                rate=best_m["cached"] / best_m["input"],
                saved=best_m["saved"],
                requests=best_m["requests"],
            )

        current_streak, longest_streak = _streaks(active_dates, today)

        # Agent summary pills
        out_agents = {
            a: dict(
                total=info["total"],
                cost=info["cost"],
                requests=info["requests"],
                sessions=len(info["sessions"]),
            )
            for a, info in agent_pills.items()
        }

        totals["sessions"] = len(sessions_map)
        totals["saved"] = totals["cost_no_cache"] - totals["cost"]
        totals["active_minutes"] = _active_minutes(timestamps)

        if prev_totals is not None:
            prev_totals["saved"] = prev_totals["cost_no_cache"] - prev_totals["cost"]

        return dict(
            generated_at=int(now * 1000),
            period=period,
            periods=list(STATS_PERIODS),
            days=(today - start_date).days + 1 if start_date else None,
            agent=agent,
            agents=out_agents,
            totals=totals,
            previous=prev_totals,
            streak=dict(current=current_streak, longest=longest_streak, active_days=len(active_dates),
                        window_days=(today - window_date).days + 1),
            buckets=out_buckets,
            heatmap=dict(period=heatmap_period, grid=heatmap),
            models=out_models,
            projects=out_projects,
            subagents=dict(
                sessions=len(subagent_stats["sessions"]),
                total=subagent_stats["total"],
                cost=subagent_stats["cost"],
                requests=subagent_stats["requests"],
            ),
            records=dict(
                heaviest_session=heaviest,
                busiest_day=busiest_day,
                max_context=max_context,
                most_cached=most_cached,
                long_requests=totals["long_requests"],
            ),
            unpriced=sorted(unpriced),
        )
