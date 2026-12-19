"""Per-agent token usage ledger for Doji runs (claude, agy/Antigravity, codex, opencode).

Each coding-agent run streams NDJSON events; `UsageAccumulator` pulls token counts out of
them and `UsageLedger` persists daily totals per agent at ~/.config/doji/usage.json.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .branding import config_dir
from .config import AGENT_NAMES

TRACKED_AGENTS = ("claude", "agy", "codex")
# Two resetsAt values within this many seconds name the same plan window.
WINDOW_MATCH_SECONDS = 600
FIELDS = ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _from_usage_dict(u: dict[str, Any]) -> dict[str, int]:
    """Normalise the usage shapes the CLIs emit (Anthropic, OpenAI/Codex, Antigravity, Gemini)."""
    out = _raw_usage(u)
    if "cached_input_tokens" in u:
        # OpenAI/Codex count cached tokens inside input_tokens; keep the buckets disjoint.
        out["inputTokens"] = max(0, out["inputTokens"] - out["cacheReadTokens"])
    return out


def _raw_usage(u: dict[str, Any]) -> dict[str, int]:
    return {
        "inputTokens": _int(
            u.get("input_tokens") or u.get("inputTokens") or u.get("prompt_tokens")
            or u.get("promptTokenCount") or u.get("prompt_token_count")
        ),
        "outputTokens": _int(
            u.get("output_tokens") or u.get("outputTokens") or u.get("completion_tokens")
            or u.get("candidatesTokenCount") or u.get("candidates_token_count")
        ),
        "cacheReadTokens": _int(
            u.get("cache_read_input_tokens") or u.get("cacheReadInputTokens") or u.get("cache_read_tokens")
            or u.get("cached_input_tokens") or u.get("cachedContentTokenCount")
        ),
        "cacheWriteTokens": _int(u.get("cache_creation_input_tokens") or u.get("cacheCreationInputTokens")),
    }


def _same_window(a: Any, b: Any) -> bool:
    # An unused window may not report its reset time yet (0); treat it as the same window.
    a, b = _int(a), _int(b)
    return not a or not b or abs(a - b) <= WINDOW_MATCH_SECONDS


def _has_tokens(d: dict[str, int]) -> bool:
    return any(d.values())


class UsageAccumulator:
    """Collects token usage for one run from that run's stream events."""

    def __init__(self, agent: str) -> None:
        self.agent = agent
        self._final: dict[str, int] | None = None  # authoritative run total (claude result event)
        self._turns: list[dict[str, int]] = []  # codex turn.completed totals
        self._steps: dict[Any, dict[str, int]] = {}  # agy per-step usage, deduped by step index
        self.costUSD: float = 0.0
        self.limits: dict[str, dict[str, Any]] = {}  # plan windows from claude rate_limit_event
        # First utilisation seen in this run, per window: the run's share is latest minus this.
        self._limit_start: dict[str, dict[str, Any]] = {}
        self.plan_group: str = ""  # Antigravity quota group the readings belong to
        self.thread_id: str = ""  # Codex thread, to find its session log

    def _feed_rate_limit(self, info: dict[str, Any]) -> None:
        windows = info.get("unifiedWindows")
        if not isinstance(windows, dict):
            # Older CLIs only report the window that is currently binding.
            kind = info.get("rateLimitType")
            if isinstance(kind, str) and isinstance(info.get("utilization"), (int, float)):
                windows = {kind: info}
            else:
                return
        self.feed_plan_reading(windows)

    def feed_plan_reading(self, windows: dict[str, Any]) -> None:
        """One reading of the plan windows: {name: {"utilization": 0..1, "resetsAt": epoch}}."""
        for name, win in windows.items():
            if not isinstance(win, dict) or not isinstance(win.get("utilization"), (int, float)):
                continue
            name = str(name)
            util = float(win["utilization"])
            resets_at = _int(win.get("resetsAt") or win.get("resets_at"))
            start = self._limit_start.get(name)
            if start is not None and not start["resetsAt"]:
                start["resetsAt"] = resets_at
            if start is None or not _same_window(start["resetsAt"], resets_at):
                # First reading, or the window rolled over mid-run: measure from here.
                self._limit_start[name] = {"utilization": util, "resetsAt": resets_at}
            self.limits[name] = {
                "utilization": util,
                "resetsAt": resets_at,
                "status": str(win.get("status") or ""),
            }

    def plan_deltas(self) -> dict[str, float]:
        """How much of each plan window (0..1) this run used and the ledger doesn't have yet."""
        out: dict[str, float] = {}
        for name, win in self.limits.items():
            start = self._limit_start.get(name)
            if start is None:
                continue
            out[name] = max(0.0, win["utilization"] - start["utilization"])
        return out

    def plan_saved(self) -> None:
        """What was used so far is in the ledger; a later reading adds only what comes after it."""
        self._limit_start = {name: dict(win) for name, win in self.limits.items()}

    def feed(self, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        etype = event.get("type") or event.get("event") or ""

        if etype == "thread.started" and event.get("thread_id"):
            self.thread_id = str(event["thread_id"])
            return

        # Claude: plan limit utilisation (5-hour / weekly windows), 0..1 fractions.
        if etype == "rate_limit_event" and isinstance(event.get("rate_limit_info"), dict):
            self._feed_rate_limit(event["rate_limit_info"])
            return

        # Claude: the final `result` event carries the whole run's usage and cost.
        if etype == "result" and isinstance(event.get("usage"), dict):
            self._final = _from_usage_dict(event["usage"])
            cost = event.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                self.costUSD = float(cost)
            return

        # Codex: one `turn.completed` per turn with that turn's usage.
        if etype == "turn.completed" and isinstance(event.get("usage"), dict):
            self._turns.append(_from_usage_dict(event["usage"]))
            return

        # Antigravity: a `result` object may carry totals; otherwise steps carry their own counts.
        if etype == "result" and isinstance(event.get("result"), dict):
            res = event["result"]
            for key in ("usage", "usage_metadata", "usageMetadata", "token_usage"):
                if isinstance(res.get(key), dict):
                    found = _from_usage_dict(res[key])
                    if _has_tokens(found):
                        self._final = found
                        return
            found = _from_usage_dict(res)
            if _has_tokens(found):
                self._final = found
            return

        if etype == "step_update" and isinstance(event.get("step_update"), dict):
            su = event["step_update"]
            src = su.get("usage") if isinstance(su.get("usage"), dict) else su
            found = _from_usage_dict(src)
            if _has_tokens(found):
                self._steps[su.get("step_index", len(self._steps))] = found
            return

        # Generic fallback (opencode and other stream-json variants).
        if isinstance(event.get("usage"), dict):
            found = _from_usage_dict(event["usage"])
            if _has_tokens(found):
                self._turns.append(found)

    def totals(self) -> dict[str, int]:
        if self._final is not None:
            return dict(self._final)
        out = {f: 0 for f in FIELDS}
        for part in [*self._turns, *self._steps.values()]:
            for f in FIELDS:
                out[f] += part.get(f, 0)
        return out


def _share_key(group: str, window: str) -> str:
    # Antigravity groups (Gemini; Claude and GPT) have separate allowances.
    return f"{group}/{window}" if group else window


def _with_plan_share(limits: dict[str, Any], plan_share: Any) -> dict[str, Any]:
    """Copy of limits where each window carries dojiUtilization: Doji's part of the used share."""
    shares_by_agent = plan_share if isinstance(plan_share, dict) else {}
    out: dict[str, Any] = {}
    for agent, entry in limits.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("windows"), dict):
            out[agent] = entry
            continue
        shares = shares_by_agent.get(agent) if isinstance(shares_by_agent.get(agent), dict) else {}
        windows = {}
        for name, win in entry["windows"].items():
            win = dict(win) if isinstance(win, dict) else {}
            share = shares.get(_share_key(str(entry.get("group") or ""), name))
            doji = 0.0
            if isinstance(share, dict) and _same_window(share.get("resetsAt"), win.get("resetsAt")):
                doji = min(float(share.get("doji") or 0.0), float(win.get("utilization") or 0.0))
            win["dojiUtilization"] = round(doji, 6)
            windows[name] = win
        out[agent] = {**entry, "windows": windows}
    return out


class UsageLedger:
    """Thread-safe JSON ledger: {"days": {"YYYY-MM-DD": {agent: {fields..., runs, costUSD}}}}."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "usage.json")
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("days"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"days": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def record(self, agent: str, acc: UsageAccumulator, day: str | None = None, *, include_plan: bool = True) -> None:
        # Runs with no reported usage still count, so the panel shows the agent was used.
        totals = acc.totals()
        day = day or time.strftime("%Y-%m-%d")
        with self._lock:
            data = self._load()
            bucket = data["days"].setdefault(day, {}).setdefault(agent, {f: 0 for f in FIELDS} | {"runs": 0, "costUSD": 0.0})
            for f in FIELDS:
                bucket[f] = _int(bucket.get(f)) + totals.get(f, 0)
            bucket["runs"] = _int(bucket.get("runs")) + 1
            bucket["costUSD"] = round(float(bucket.get("costUSD") or 0.0) + acc.costUSD, 6)
            if include_plan:
                self._apply_plan(data, agent, acc)
            self._save(data)

    def record_plan(self, agent: str, acc: UsageAccumulator) -> None:
        """Save plan readings that arrive after the run was recorded (Codex logs, agy usage)."""
        if not acc.limits:
            return
        with self._lock:
            data = self._load()
            self._apply_plan(data, agent, acc)
            self._save(data)

    def _apply_plan(self, data: dict[str, Any], agent: str, acc: UsageAccumulator) -> None:
        if not acc.limits:
            return
        entry: dict[str, Any] = {"windows": acc.limits, "updatedAt": int(time.time())}
        if acc.plan_group:
            entry["group"] = acc.plan_group
        data.setdefault("limits", {})[agent] = entry
        self._add_plan_share(data, agent, acc)
        acc.plan_saved()

    @staticmethod
    def _add_plan_share(data: dict[str, Any], agent: str, acc: UsageAccumulator) -> None:
        """Add this run's plan use to Doji's running share of each window; restart on window reset."""
        shares = data.setdefault("planShare", {}).setdefault(agent, {})
        for name, delta in acc.plan_deltas().items():
            win = acc.limits[name]
            key = _share_key(acc.plan_group, name)
            prev = shares.get(key)
            if not isinstance(prev, dict) or not _same_window(prev.get("resetsAt"), win["resetsAt"]):
                prev = {"resetsAt": win["resetsAt"], "doji": 0.0}
            doji = min(float(prev.get("doji") or 0.0) + delta, win["utilization"])
            shares[key] = {"resetsAt": win["resetsAt"] or _int(prev.get("resetsAt")), "doji": round(doji, 6)}

    def reset(self) -> None:
        with self._lock:
            self._save({"days": {}})

    def summary(self, now: float | None = None) -> dict[str, Any]:
        """Totals per agent for today, the last 7 days, the last 30 days, and all time."""
        now = now or time.time()
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        week = {time.strftime("%Y-%m-%d", time.localtime(now - 86400 * i)) for i in range(7)}
        month = {time.strftime("%Y-%m-%d", time.localtime(now - 86400 * i)) for i in range(30)}
        with self._lock:
            loaded = self._load()
        days = loaded["days"]
        limits = loaded.get("limits") if isinstance(loaded.get("limits"), dict) else {}
        limits = _with_plan_share(limits, loaded.get("planShare"))

        def empty() -> dict[str, Any]:
            return {f: 0 for f in FIELDS} | {"runs": 0, "costUSD": 0.0, "totalTokens": 0}

        agents_seen = set(TRACKED_AGENTS)
        for per_agent in days.values():
            agents_seen.update(per_agent.keys())
        periods = {"today": {today}, "week": week, "month": month, "all": None}
        result: dict[str, Any] = {}
        for agent in sorted(agents_seen, key=lambda a: (a not in TRACKED_AGENTS, TRACKED_AGENTS.index(a) if a in TRACKED_AGENTS else 0, a)):
            entry: dict[str, Any] = {"id": agent, "label": AGENT_NAMES.get(agent, agent)}
            for pname, pdays in periods.items():
                agg = empty()
                for day, per_agent in days.items():
                    if pdays is not None and day not in pdays:
                        continue
                    b = per_agent.get(agent)
                    if not isinstance(b, dict):
                        continue
                    for f in FIELDS:
                        agg[f] += _int(b.get(f))
                    agg["runs"] += _int(b.get("runs"))
                    agg["costUSD"] = round(agg["costUSD"] + float(b.get("costUSD") or 0.0), 6)
                agg["totalTokens"] = sum(agg[f] for f in FIELDS)
                entry[pname] = agg
            result[agent] = entry
        return {"agents": list(result.values()), "limits": limits, "path": str(self.path)}
