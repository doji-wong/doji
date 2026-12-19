"""Plan-limit readings (5-hour and weekly windows) of the coding agents.

What a run used is the difference between a reading before it and one after it:
- Claude: `claude -p /usage` before and after the run, without asking the model anything (the
  streamed `rate_limit_event` rounds differently from `/usage`, so mixing them invents +1% per run).
- The fast engine asks Codex before and after (FastEngine.read_plan).
- Codex: read the run's own session log (~/.codex/sessions/**/rollout-*-<thread>.jsonl),
  whose `token_count` events carry `rate_limits.primary` (5-hour) and `.secondary` (weekly).
- Antigravity: `agy usage --json` before and after the run. Its quota is split into model
  groups (Gemini; Claude and GPT), each with its own 5-hour and weekly bucket.

Readings are fed into the run's UsageAccumulator as 0..1 utilisation, keyed five_hour / seven_day.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import codex_home
from .usage_ledger import UsageAccumulator

Reading = dict[str, dict[str, Any]]  # window name -> {"utilization", "resetsAt"}

_CODEX_WINDOWS = {"primary": "five_hour", "secondary": "seven_day"}
_AGY_WINDOWS = {"5h": "five_hour", "weekly": "seven_day"}
_AGY_THIRD_PARTY_HINTS = ("claude", "gpt", "opus", "sonnet")


def _epoch(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value:
        try:
            return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0
    return 0


# ---- Claude ----

_CLAUDE_USAGE = ["-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config", "--setting-sources", ""]
_CLAUDE_WINDOWS = {"session": "five_hour", "week (all models)": "seven_day"}
_CLAUDE_LINE = re.compile(r"^Current (session|week \(all models\)): (\d+(?:\.\d+)?)% used(?:.*\bresets (.+?) \(([^)]+)\))?", re.MULTILINE)


def claude_reading(binary: str, timeout: float = 20.0) -> Reading:
    """What Claude's plan says now; {} when it can't be read, or there is no plan."""
    try:
        proc = subprocess.run(
            [binary, *_CLAUDE_USAGE], capture_output=True, text=True, timeout=timeout, check=False,
            stdin=subprocess.DEVNULL, cwd=tempfile.gettempdir(),
        )
        data = json.loads(proc.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return parse_claude_usage(str(data.get("result") or "")) if isinstance(data, dict) else {}


def parse_claude_usage(text: str, now: datetime | None = None) -> Reading:
    return {
        _CLAUDE_WINDOWS[window]: {"utilization": min(1.0, float(used) / 100.0), "resetsAt": _claude_reset(when, zone, now)}
        for window, used, when, zone in _CLAUDE_LINE.findall(text)
    }


def _claude_reset(when: str, zone: str, now: datetime | None = None) -> int:
    """"Dec 19, 6:50pm" or "6:50pm" in that time zone, as seconds since 1970; 0 when it can't be read."""
    try:
        now = (now or datetime.now().astimezone()).astimezone(ZoneInfo(zone))
    except (KeyError, ValueError, OSError):
        return 0
    for form in ("%b %d, %I:%M%p", "%b %d, %I%p", "%I:%M%p", "%I%p"):
        dated = form.startswith("%b")
        try:
            at = datetime.strptime(f"{now.year} {when}" if dated else f"{now:%Y-%m-%d} {when}", f"%Y {form}" if dated else f"%Y-%m-%d {form}")
        except ValueError:
            continue
        at = at.replace(tzinfo=now.tzinfo)
        if at < now - timedelta(minutes=10):   # it is always ahead: after New Year, or after midnight
            at = at.replace(year=at.year + 1) if dated else at + timedelta(days=1)
        return int(at.timestamp())
    return 0


# ---- Antigravity ----


def agy_snapshot(binary: str, timeout: float = 15.0) -> dict[str, dict[str, Any]]:
    """{group id: {"name", "windows": Reading}} from `agy usage --json`; {} when unavailable."""
    try:
        proc = subprocess.run(
            [binary, "usage", "--json"], capture_output=True, text=True, timeout=timeout, check=False
        )
        data = json.loads(proc.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return parse_agy_usage(data)


def parse_agy_usage(data: Any) -> dict[str, dict[str, Any]]:
    groups = (((data or {}).get("command") or {}).get("data") or {}).get("groups")
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(groups, list):
        return out
    for group in groups:
        if not isinstance(group, dict):
            continue
        windows: Reading = {}
        gid = ""
        for bucket in group.get("buckets") or []:
            if not isinstance(bucket, dict) or not isinstance(bucket.get("remaining_fraction"), (int, float)):
                continue
            window = _AGY_WINDOWS.get(str(bucket.get("window")))
            if not window:
                continue
            # Bucket ids look like "gemini-weekly" / "3p-5h": the prefix names the group.
            gid = gid or str(bucket.get("id") or "").rsplit("-", 1)[0]
            windows[window] = {
                "utilization": max(0.0, min(1.0, 1.0 - float(bucket["remaining_fraction"]))),
                "resetsAt": _epoch(bucket.get("reset_time")),
            }
        if windows:
            gid = gid or str(group.get("name") or f"group{len(out)}")
            out[gid] = {"name": str(group.get("name") or gid), "windows": windows}
    return out


def pick_agy_group(before: dict[str, Any], after: dict[str, Any], model: str | None) -> str | None:
    """The group this run drew on: the one whose usage rose most, else the model's group."""
    best, best_rise = None, 0.0
    for gid, grp in after.items():
        prev = (before.get(gid) or {}).get("windows", {})
        rise = sum(
            max(0.0, w["utilization"] - prev.get(name, {}).get("utilization", w["utilization"]))
            for name, w in grp["windows"].items()
        )
        if rise > best_rise:
            best, best_rise = gid, rise
    if best:
        return best
    hint = (model or "").lower()
    third_party = any(h in hint for h in _AGY_THIRD_PARTY_HINTS)
    for gid, grp in after.items():
        is_3p = gid.startswith("3p") or "claude" in grp["name"].lower()
        if is_3p == third_party:
            return gid
    return next(iter(after), None)


def feed_agy(acc: UsageAccumulator, before: dict[str, Any], after: dict[str, Any], model: str | None) -> None:
    gid = pick_agy_group(before, after, model)
    if not gid:
        return
    acc.plan_group = after[gid]["name"]
    for snap in (before, after):
        grp = snap.get(gid)
        if grp:
            acc.feed_plan_reading(grp["windows"])


# ---- Codex ----


def codex_rollout(thread_id: str, since: float, root: Path | None = None) -> Path | None:
    """The session log for this thread, searched only among files touched since the run began."""
    sessions = (root or codex_home()) / "sessions"
    if not thread_id or not sessions.is_dir():
        return None
    for path in sessions.rglob(f"rollout-*{thread_id}.jsonl"):
        try:
            if path.stat().st_mtime >= since - 1:
                return path
        except OSError:
            continue
    return None


def codex_readings(path: Path, since: float) -> list[Reading]:
    """Plan readings logged at or after `since`, oldest first."""
    out: list[Reading] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        if '"rate_limits"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if _epoch(event.get("timestamp")) < int(since):
            continue
        limits = (event.get("payload") or {}).get("rate_limits")
        if not isinstance(limits, dict):
            continue
        reading: Reading = {}
        for key, window in _CODEX_WINDOWS.items():
            win = limits.get(key)
            if isinstance(win, dict) and isinstance(win.get("used_percent"), (int, float)):
                reading[window] = {
                    "utilization": max(0.0, min(1.0, float(win["used_percent"]) / 100.0)),
                    "resetsAt": _epoch(win.get("resets_at")),
                }
        if reading:
            out.append(reading)
    return out


def feed_codex(acc: UsageAccumulator, since: float, root: Path | None = None) -> None:
    path = codex_rollout(acc.thread_id, since, root)
    if path is None:
        return
    for reading in codex_readings(path, since):
        acc.feed_plan_reading(reading)
