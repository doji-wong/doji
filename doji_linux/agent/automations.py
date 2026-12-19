"""Automations: saved prompts that Doji runs on a schedule or when something happens on the desktop.

An automation is a prompt plus a trigger. When the trigger fires, the engine sends the rendered
prompt through the normal agent run (fast path, learned skills, Cowork), with two extra rules
because nobody is watching:

- budget "local_only" (the default) runs only prompts the instant fast path or a learned skill can
  handle; anything that would need the coding agent is skipped and reported instead of spending quota.
- runs are unattended, so the agent treats safetyMode as confirm_destructive.

Triggers:
  {"type": "schedule", "at": "09:00", "days": "daily" | "weekdays" | "weekends" | [0..6]}
  {"type": "every", "minutes": 30}
  {"type": "window_open", "match": "firefox"}       # matched against window class and title
  {"type": "file_added", "dir": "~/Downloads", "glob": "*.pdf"}   # new files only, once settled
  {"type": "notification", "match": "slack", "field": "app" | "any"}   # desktop notifications, not on a Mac
  {"type": "idle", "minutes": 10}                   # once per idle stretch (the shell or the Mac app tells)
  {"type": "return", "minutes": 10}                 # when you come back after at least N minutes away

Stored in ~/.config/doji/automations.json.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..branding import APP_NAME, IS_MAC, automations_path

TRIGGER_TYPES = frozenset({"schedule", "every", "window_open", "file_added", "notification", "idle", "return"})
BUDGETS = frozenset({"local_only", "allow_llm"})
NOTIFY_MODES = frozenset({"on_failure", "always", "never"})
LOCAL_TIERS = frozenset({"instant", "learned"})
NO_SUCH_AUTOMATION = "That automation isn't there any more."
NO_NOTIFICATIONS = "macOS doesn't show one app the notifications of another, so Doji can't do things when one comes in."
KEPT_PRIVATE = "Private mode is on, and this automation would show the agent something from another app."

# A scheduled run missed by more than this (suspend, daemon down) is skipped, not run late.
SCHEDULE_GRACE_SECONDS = 15 * 60
MIN_EVERY_MINUTES = 1
TICK_SECONDS = 20.0
BUSY_WAIT_LIMIT_SECONDS = 300.0
FILE_SCAN_SECONDS = 5.0
WINDOW_LOOK_SECONDS = 2.0
# Input Doji itself sends (wtype, pointer glides) can end an idle stretch; a "back" report this soon
# after an automation run is treated as Doji's own input, not the user returning.
SYNTHETIC_INPUT_SECONDS = 10.0
NOTIFY_MATCH = "type='method_call',interface='org.freedesktop.Notifications',member='Notify'"
# In-progress downloads and editor temp files are never treated as new files.
_PARTIAL_SUFFIXES = (".part", ".crdownload", ".download", ".tmp", ".partial", ".swp", "~")

_KIND_GLOBS = {
    "file": "*", "files": "*", "anything": "*",
    "pdf": "*.pdf", "pdfs": "*.pdf",
    "image": "*.png,*.jpg,*.jpeg,*.webp,*.gif", "images": "*.png,*.jpg,*.jpeg,*.webp,*.gif",
    "picture": "*.png,*.jpg,*.jpeg,*.webp,*.gif", "screenshot": "*.png",
    "video": "*.mp4,*.mkv,*.webm,*.mov", "zip": "*.zip", "archive": "*.zip,*.tar,*.gz,*.xz,*.zst,*.7z",
    "torrent": "*.torrent", "doc": "*.doc,*.docx,*.odt", "spreadsheet": "*.xls,*.xlsx,*.ods,*.csv", "csv": "*.csv",
}
_NAMED_DIRS = {
    "downloads": "~/Downloads", "download": "~/Downloads", "desktop": "~/Desktop", "documents": "~/Documents",
    "pictures": "~/Pictures", "screenshots": "~/Pictures/Screenshots", "videos": "~/Videos", "music": "~/Music", "home": "~",
}
# What can be in a prompt and comes out of an app's window or notification.
_FROM_AN_APP = re.compile(r"\{(?:title|body|app|class)\}")

_DAY_NAMES = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5, "sun": 6, "sunday": 6,
}


class AutomationError(ValueError):
    """Raised for an automation definition that cannot be saved."""


@dataclass
class Automation:
    id: str
    name: str
    trigger: dict[str, Any]
    prompt: str
    budget: str = "local_only"
    notify: str = "on_failure"
    enabled: bool = True
    cooldownSeconds: int = 60
    maxRunsPerHour: int = 6
    lastRunAt: float = 0.0
    lastResult: str | None = None
    lastOk: bool | None = None
    runCount: int = 0
    createdAt: float = field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Trigger normalisation and schedule math
# ---------------------------------------------------------------------------


def parse_days(value: Any) -> list[int]:
    """Normalise a days spec to sorted weekday numbers (Mon=0)."""
    if value is None or value == "" or value == "daily":
        return list(range(7))
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("daily", "every day", "day", "everyday"):
            return list(range(7))
        if v in ("weekdays", "weekday"):
            return [0, 1, 2, 3, 4]
        if v in ("weekends", "weekend"):
            return [5, 6]
        parts = [p for p in re.split(r"[\s,]+", v) if p]
        out: set[int] = set()
        for p in parts:
            if "-" in p:
                a, _, b = p.partition("-")
                if a in _DAY_NAMES and b in _DAY_NAMES:
                    i, j = _DAY_NAMES[a], _DAY_NAMES[b]
                    k = i
                    while True:
                        out.add(k)
                        if k == j:
                            break
                        k = (k + 1) % 7
                    continue
            if p.rstrip("s") in _DAY_NAMES:
                out.add(_DAY_NAMES[p.rstrip("s")])
            elif p in _DAY_NAMES:
                out.add(_DAY_NAMES[p])
            else:
                raise AutomationError(f"Unknown day '{p}'.")
        if not out:
            raise AutomationError("No days given.")
        return sorted(out)
    if isinstance(value, (list, tuple)):
        out = sorted({int(d) for d in value})
        if not out or any(d < 0 or d > 6 for d in out):
            raise AutomationError("Days must be numbers 0 (Mon) to 6 (Sun).")
        return out
    raise AutomationError("Unsupported days value.")


def parse_clock(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*", str(value or "").lower())
    if not m:
        raise AutomationError(f"Unreadable time '{value}'. Use HH:MM.")
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= hour <= 12:
            raise AutomationError(f"Unreadable time '{value}'.")
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    if hour > 23 or minute > 59:
        raise AutomationError(f"Unreadable time '{value}'.")
    return hour, minute


def _named_dir(name: str) -> str:
    """The folder the user means, or what they wrote when it is no name."""
    folder = _NAMED_DIRS.get(name.lower(), name)
    if not IS_MAC:
        return folder
    if name.lower() == "videos":
        return "~/Movies"
    if name.lower() != "screenshots":
        return folder
    # Where macOS puts them: on the desktop, unless the user picked another place.
    try:
        said = subprocess.run(["/usr/bin/defaults", "read", "com.apple.screencapture", "location"], capture_output=True, text=True, timeout=5.0, check=False)
        return said.stdout.strip() or "~/Desktop"
    except (OSError, subprocess.SubprocessError):
        return "~/Desktop"


def normalize_trigger(trigger: Any) -> dict[str, Any]:
    if not isinstance(trigger, dict):
        raise AutomationError("trigger must be an object.")
    kind = str(trigger.get("type") or "")
    if kind not in TRIGGER_TYPES:
        raise AutomationError(f"Unknown trigger type '{kind}'. Use one of: {', '.join(sorted(TRIGGER_TYPES))}.")
    if kind == "schedule":
        hour, minute = parse_clock(str(trigger.get("at") or ""))
        return {"type": "schedule", "at": f"{hour:02d}:{minute:02d}", "days": parse_days(trigger.get("days"))}
    if kind == "every":
        try:
            minutes = int(trigger.get("minutes"))
        except (TypeError, ValueError):
            raise AutomationError("An 'every' trigger needs whole minutes.") from None
        if minutes < MIN_EVERY_MINUTES:
            raise AutomationError(f"An 'every' trigger needs at least {MIN_EVERY_MINUTES} minute.")
        return {"type": "every", "minutes": minutes}
    if kind in ("idle", "return"):
        try:
            minutes = int(trigger.get("minutes", 5 if kind == "return" else 0))
        except (TypeError, ValueError):
            raise AutomationError(f"An '{kind}' trigger needs whole minutes.") from None
        if minutes < 1:
            raise AutomationError(f"An '{kind}' trigger needs at least 1 minute.")
        return {"type": kind, "minutes": minutes}
    if kind == "notification":
        match = str(trigger.get("match") or "").strip()
        if not match:
            raise AutomationError("A 'notification' trigger needs a 'match' (app name or text).")
        field_ = str(trigger.get("field") or "any")
        if field_ not in ("app", "any"):
            raise AutomationError("A 'notification' field must be 'app' or 'any'.")
        return {"type": "notification", "match": match, "field": field_}
    if kind == "file_added":
        raw_dir = str(trigger.get("dir") or "").strip()
        if not raw_dir:
            raise AutomationError("A 'file_added' trigger needs a 'dir'.")
        directory = os.path.normpath(os.path.expanduser(_named_dir(raw_dir)))
        if not os.path.isabs(directory):
            raise AutomationError("A 'file_added' dir must be an absolute path or start with ~.")
        globs = ",".join(g.strip() for g in str(trigger.get("glob") or "*").split(",") if g.strip()) or "*"
        return {"type": "file_added", "dir": directory, "glob": globs}
    match = str(trigger.get("match") or "").strip()
    if not match:
        raise AutomationError("A 'window_open' trigger needs a 'match' (app class or title text).")
    return {"type": "window_open", "match": match}


def describe_trigger(trigger: dict[str, Any]) -> str:
    """When it runs, in words: "every weekday at 09:00"."""
    kind = trigger.get("type")
    if kind == "schedule":
        days = trigger.get("days") or list(range(7))
        if days == list(range(7)):
            when = "every day"
        elif days == [0, 1, 2, 3, 4]:
            when = "every weekday"
        elif days == [5, 6]:
            when = "on weekends"
        else:
            names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            when = "on " + ", ".join(names[d] for d in days)
        return f"{when} at {trigger.get('at')}"
    if kind == "every":
        return f"every {_how_long(trigger)}".replace("every 1 ", "every ")
    if kind == "window_open":
        return f"when {trigger.get('match')} opens"
    if kind == "idle":
        return f"when you've been away for {_how_long(trigger)}"
    if kind == "return":
        return f"when you're back after {_how_long(trigger)}"
    if kind == "notification":
        return f"on a notification {'from' if trigger.get('field') == 'app' else 'about'} {trigger.get('match')}"
    if kind == "file_added":
        home = os.path.expanduser("~")
        d = str(trigger.get("dir") or "")
        d = "~" + d[len(home):] if d == home or d.startswith(home + os.sep) else d
        g = str(trigger.get("glob") or "*")
        kinds = g.replace("*.", "").replace(",", " or ") if re.fullmatch(r"\*\.\w+(,\*\.\w+)*", g) else ("" if g == "*" else g)
        return f"on a new {kinds} file in {d}".replace("  ", " ")
    return str(kind)


def _how_long(trigger: dict[str, Any]) -> str:
    minutes = int(trigger.get("minutes") or 0)
    count, unit = (minutes // 60, "hour") if minutes >= 60 and minutes % 60 == 0 else (minutes, "minute")
    return f"{count} {unit}{'' if count == 1 else 's'}"


def last_scheduled_at(trigger: dict[str, Any], now: datetime) -> datetime | None:
    """The most recent scheduled moment at or before `now` (within the last 7 days)."""
    hour, minute = parse_clock(trigger["at"])
    days = set(trigger.get("days") or range(7))
    for back in range(0, 8):
        day = now - timedelta(days=back)
        cand = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand <= now and cand.weekday() in days:
            return cand
    return None


def is_due(a: Automation, now_ts: float) -> bool:
    """Whether a time-based automation should fire at `now_ts`."""
    kind = a.trigger.get("type")
    if kind == "every":
        anchor = max(a.lastRunAt, a.createdAt)
        return now_ts - anchor >= int(a.trigger["minutes"]) * 60
    if kind == "schedule":
        slot = last_scheduled_at(a.trigger, datetime.fromtimestamp(now_ts))
        if slot is None:
            return False
        slot_ts = slot.timestamp()
        return slot_ts >= a.createdAt and a.lastRunAt < slot_ts and now_ts - slot_ts <= SCHEDULE_GRACE_SECONDS
    return False


def file_matches(trigger: dict[str, Any], name: str) -> bool:
    if name.startswith(".") or name.lower().endswith(_PARTIAL_SUFFIXES):
        return False
    return any(fnmatch.fnmatch(name.lower(), g.lower()) for g in str(trigger.get("glob") or "*").split(","))


def notification_matches(trigger: dict[str, Any], app: str, title: str, body: str) -> bool:
    needle = str(trigger.get("match") or "").lower()
    if not needle:
        return False
    if trigger.get("field") == "app":
        return needle in app.lower()
    return needle in app.lower() or needle in title.lower() or needle in body.lower()


def parse_notify_message(line: str) -> dict[str, str] | None:
    """Decode one `busctl monitor --json=short` line for a Notify call into {app, title, body}."""
    try:
        msg = json.loads(line)
    except ValueError:
        return None
    if not isinstance(msg, dict) or msg.get("member") != "Notify" or msg.get("type") != "method_call":
        return None
    data = (msg.get("payload") or {}).get("data")
    if not isinstance(data, list) or len(data) < 5:
        return None
    return {"app": str(data[0] or ""), "title": str(data[3] or ""), "body": str(data[4] or "")}


def window_matches(a: Automation, window_class: str, title: str) -> bool:
    needle = str(a.trigger.get("match") or "").lower()
    return bool(needle) and (needle in window_class.lower() or needle in title.lower())


_FILE_REF_RE = re.compile(r"(?i)\b(?:this|that|the|new)\s+(?:file|download|pdf|image|picture|screenshot|video)\b|\bit\b")


def attach_file_path(prompt: str, path: str) -> str:
    quoted = f'"{path}"' if any(c.isspace() for c in path) else path
    if _FILE_REF_RE.search(prompt):
        return _FILE_REF_RE.sub(lambda _m: quoted, prompt, count=1)
    return f"{prompt} {quoted}"


class _SafeVars(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render_prompt(template: str, variables: dict[str, Any]) -> str:
    try:
        return template.format_map(_SafeVars({k: str(v) for k, v in variables.items()}))
    except (ValueError, IndexError):
        return template


# ---------------------------------------------------------------------------
# Natural-language creation ("every weekday at 9am open my mail")
# ---------------------------------------------------------------------------

_SEP = r"(?:\s*[,:]\s*|\s+(?:do|then)\s+|\s*[,:]?\s*(?:do|then)\s+)"
_DAYS_WORD = r"(day|weekday|weekdays|weekend|weekends|morning|evening|night|mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:rs?|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"

_SCHEDULE_RE = re.compile(
    rf"(?i)^(?:every|each|on)\s+{_DAYS_WORD}s?\s+at\s+(\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm)?)(?:{_SEP}|\s+)(.+)$"
)
_DAILY_AT_RE = re.compile(rf"(?i)^(?:daily\s+)?at\s+(\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm)?)\s+(?:every\s*day|daily)(?:{_SEP}|\s+)(.+)$")
_EVERY_RE = re.compile(
    rf"(?i)^every\s+(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours)(?:{_SEP}|\s+)(.+)$"
)
_EVERY_UNIT_RE = re.compile(rf"(?i)^every\s+(minute|hour)(?:{_SEP}|\s+)(.+)$")
# Window triggers need an explicit separator so ordinary questions ("when firefox opens slowly what…") don't match.
_FILE_RE = re.compile(
    rf"(?i)^(?:when|whenever|if)\s+(?:a|an|any)?\s*(?:new\s+)?([a-z0-9]+)?\s*(?:file\s+)?"
    rf"(?:lands|appears|arrives|shows\s+up|is\s+(?:added|saved|downloaded)|gets\s+(?:added|saved|downloaded))\s+(?:in|into|to)\s+(?:my\s+)?(.+?){_SEP}(.+)$"
)
_UNIT = r"(m|min|mins|minute|minutes|h|hr|hrs|hour|hours)"
_IDLE_RE = re.compile(
    rf"(?i)^(?:when(?:ever)?|if|once)\s+i(?:'m|\s+am|\s+go|\s+have\s+been|\s+was|\s+been)?\s+(?:idle|away|afk|inactive)\s+(?:for\s+)?(\d+)\s*{_UNIT}{_SEP}(.+)$"
)
_IDLE_AFTER_RE = re.compile(rf"(?i)^after\s+(\d+)\s*{_UNIT}\s+(?:of\s+)?(?:idle|idling|inactivity|being\s+away){_SEP}(.+)$")
_RETURN_RE = re.compile(
    rf"(?i)^(?:when(?:ever)?|once)\s+i(?:'m|\s+am|\s+get)?\s+(?:come\s+back|back|return)"
    rf"(?:\s+(?:after|from)\s+(?:being\s+away\s+)?(?:for\s+)?(\d+)\s*{_UNIT}(?:\s+away)?)?{_SEP}(.+)$"
)
_NOTIFY_RE = re.compile(
    rf"(?i)^(?:when(?:ever)?|if)\s+(?:i\s+(?:get|receive)|there(?:'s|\s+is)|a)\s+(?:an?\s+)?(?:new\s+)?notification\s+"
    rf"(?:(from)\s+[\"']?(.+?)[\"']?|(?:about|mentioning|containing|with|that\s+(?:says|mentions|contains))\s+[\"']?(.+?)[\"']?)"
    rf"(?:\s+(?:arrives|comes\s+in|shows\s+up))?{_SEP}(.+)$"
)
_NOTIFIES_RE = re.compile(rf"(?i)^(?:when(?:ever)?|if)\s+([\w.-]+)\s+(?:notifies\s+me|sends\s+(?:me\s+)?a\s+notification){_SEP}(.+)$")


def _minutes(n: str, unit: str) -> int:
    return int(n) * 60 if unit.lower().startswith("h") else int(n)


_WINDOW_STRICT_RE = re.compile(rf"(?i)^(?:when|whenever)\s+(?:(.+?)\s+(?:opens|launches|starts|is\s+opened)|i\s+open\s+(.+?)){_SEP}(.+)$")


def parse_automation_request(prompt: str) -> dict[str, Any] | None:
    """Turn a natural-language automation request into {name, trigger, prompt}, or None."""
    text = prompt.strip().rstrip(".")
    m = _SCHEDULE_RE.match(text)
    if m:
        word, at, action = m.group(1).lower(), m.group(2), m.group(3).strip()
        if word in ("day", "morning", "evening", "night"):
            days: Any = "daily"
        elif word.startswith("weekday"):
            days = "weekdays"
        elif word.startswith("weekend"):
            days = "weekends"
        else:
            days = word
        hour, minute = parse_clock(at)
        return {"trigger": {"type": "schedule", "at": f"{hour:02d}:{minute:02d}", "days": days}, "prompt": action}
    m = _DAILY_AT_RE.match(text)
    if m:
        hour, minute = parse_clock(m.group(1))
        return {"trigger": {"type": "schedule", "at": f"{hour:02d}:{minute:02d}", "days": "daily"}, "prompt": m.group(2).strip()}
    m = _EVERY_RE.match(text)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        minutes = n * 60 if unit.startswith("h") else n
        return {"trigger": {"type": "every", "minutes": minutes}, "prompt": m.group(3).strip()}
    m = _EVERY_UNIT_RE.match(text)
    if m:
        minutes = 60 if m.group(1).lower() == "hour" else 1
        return {"trigger": {"type": "every", "minutes": minutes}, "prompt": m.group(2).strip()}
    m = _IDLE_RE.match(text) or _IDLE_AFTER_RE.match(text)
    if m:
        return {"trigger": {"type": "idle", "minutes": _minutes(m.group(1), m.group(2))}, "prompt": m.group(3).strip()}
    m = _RETURN_RE.match(text)
    if m:
        minutes = _minutes(m.group(1), m.group(2)) if m.group(1) else 5
        return {"trigger": {"type": "return", "minutes": minutes}, "prompt": m.group(3).strip()}
    m = _NOTIFY_RE.match(text)
    if m:
        if m.group(1):
            return {"trigger": {"type": "notification", "match": m.group(2).strip(), "field": "app"}, "prompt": m.group(4).strip()}
        return {"trigger": {"type": "notification", "match": m.group(3).strip(), "field": "any"}, "prompt": m.group(4).strip()}
    m = _NOTIFIES_RE.match(text)
    if m:
        return {"trigger": {"type": "notification", "match": m.group(1).strip(), "field": "app"}, "prompt": m.group(2).strip()}
    m = _FILE_RE.match(text)
    if m:
        kind = (m.group(1) or "file").lower()
        where = m.group(2).strip().rstrip("/")
        where = re.sub(r"(?i)\s+(?:folder|directory|dir)$", "", where)
        if kind not in _KIND_GLOBS:
            kind_glob = f"*.{kind}" if re.fullmatch(r"[a-z0-9]{1,6}", kind) else None
        else:
            kind_glob = _KIND_GLOBS[kind]
        if kind_glob and (where.lower() in _NAMED_DIRS or where.startswith(("~", "/"))):
            return {"trigger": {"type": "file_added", "dir": where, "glob": kind_glob}, "prompt": m.group(3).strip()}
        return None
    m = _WINDOW_STRICT_RE.match(text)
    if m:
        target = (m.group(1) or m.group(2) or "").strip()
        target = re.sub(r"(?i)^(?:a|an|the)\s+", "", target)
        target = re.sub(r"(?i)\s+(?:window|app)$", "", target)
        if target and len(target) <= 40:
            return {"trigger": {"type": "window_open", "match": target}, "prompt": m.group(3).strip()}
    return None


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class AutomationStore:
    """Thread-safe JSON-backed list of automations."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or automations_path()
        self._lock = threading.RLock()
        self._paused = False
        self._items: list[Automation] = self._load()

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
            self._save_locked()

    def _load(self) -> list[Automation]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if isinstance(raw, dict):
            self._paused = bool(raw.get("paused", False))
        items = raw.get("automations") if isinstance(raw, dict) else raw
        out: list[Automation] = []
        known = set(Automation.__dataclass_fields__)
        for entry in items or []:
            if not isinstance(entry, dict):
                continue
            try:
                data = {k: v for k, v in entry.items() if k in known}
                data["trigger"] = normalize_trigger(data.get("trigger"))
                out.append(Automation(**data))
            except (TypeError, AutomationError):
                continue
        return out

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 1, "paused": self._paused, "automations": [asdict(a) for a in self._items]}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def all(self) -> list[Automation]:
        with self._lock:
            return [Automation(**asdict(a)) for a in self._items]

    def get(self, automation_id: str) -> Automation | None:
        with self._lock:
            for a in self._items:
                if a.id == automation_id:
                    return Automation(**asdict(a))
        return None

    def create(self, spec: dict[str, Any], *, now: float | None = None) -> Automation:
        prompt = str(spec.get("prompt") or "").strip()
        if not prompt:
            raise AutomationError("An automation needs a prompt.")
        trigger = normalize_trigger(spec.get("trigger"))
        if IS_MAC and trigger["type"] == "notification":
            raise AutomationError(NO_NOTIFICATIONS)
        budget = str(spec.get("budget") or "local_only")
        if budget not in BUDGETS:
            raise AutomationError(f"budget must be one of: {', '.join(sorted(BUDGETS))}.")
        notify = str(spec.get("notify") or "on_failure")
        if notify not in NOTIFY_MODES:
            raise AutomationError(f"notify must be one of: {', '.join(sorted(NOTIFY_MODES))}.")
        name = str(spec.get("name") or "").strip() or f"{describe_trigger(trigger)}: {prompt[:48]}"
        a = Automation(
            id=uuid.uuid4().hex[:12],
            name=name[:80],
            trigger=trigger,
            prompt=prompt,
            budget=budget,
            notify=notify,
            enabled=bool(spec.get("enabled", True)),
            cooldownSeconds=max(0, int(spec.get("cooldownSeconds", 60))),
            maxRunsPerHour=max(1, int(spec.get("maxRunsPerHour", 6))),
            createdAt=time.time() if now is None else now,
        )
        with self._lock:
            self._items.append(a)
            self._save_locked()
        return Automation(**asdict(a))

    def delete(self, automation_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [a for a in self._items if a.id != automation_id]
            if len(self._items) == before:
                return False
            self._save_locked()
            return True

    def set_enabled(self, automation_id: str, enabled: bool) -> Automation | None:
        return self._patch(automation_id, enabled=bool(enabled))

    def allow_agent(self, automation_id: str, allowed: bool) -> Automation | None:
        return self._patch(automation_id, budget="allow_llm" if allowed else "local_only")

    def record_run(self, automation_id: str, *, at: float, ok: bool, result: str, counted: bool = True) -> None:
        def mutate(a: Automation) -> None:
            a.lastRunAt = at
            a.lastOk = ok
            a.lastResult = result[:300]
            if counted:
                a.runCount += 1

        self._patch(automation_id, _mutate=mutate)

    def _patch(self, automation_id: str, _mutate: Callable[[Automation], None] | None = None, **fields: Any) -> Automation | None:
        with self._lock:
            for a in self._items:
                if a.id == automation_id:
                    for k, v in fields.items():
                        setattr(a, k, v)
                    if _mutate:
                        _mutate(a)
                    self._save_locked()
                    return Automation(**asdict(a))
        return None


# ---------------------------------------------------------------------------
# Hyprland event socket
# ---------------------------------------------------------------------------


def hyprland_event_socket_path() -> Path | None:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig:
        return None
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    for base in (Path(runtime) / "hypr", Path("/tmp/hypr")):
        p = base / sig / ".socket2.sock"
        if p.exists():
            return p
    return None


def parse_hypr_event(line: str) -> tuple[str, dict[str, str]] | None:
    """Parse one socket2 line. Only the events automations use are decoded."""
    name, sep, data = line.strip().partition(">>")
    if not sep:
        return None
    if name == "openwindow":
        parts = data.split(",", 3)
        if len(parts) < 4:
            return None
        address, workspace, window_class, title = parts
        return "window_open", {"address": address, "workspace": workspace, "class": window_class, "title": title}
    return None


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class AutomationEngine:
    """Watches triggers and runs automations one at a time through the agent."""

    def __init__(
        self,
        store: AutomationStore,
        *,
        runner: Callable[[dict[str, Any]], dict[str, Any]],
        tier_predictor: Callable[[dict[str, Any]], str],
        busy_provider: Callable[[], bool] = lambda: False,
        notifier: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.time,
        event_socket_path: Callable[[], Path | None] = hyprland_event_socket_path,
        every_window: Callable[[], dict[str, Any]] | None = None,
        shares: Callable[[str], bool] = lambda _app: True,
    ) -> None:
        """`every_window`: the windows there are now, where nothing tells when one opens (mac/windows.py).
        `shares`: may the agent know something from this app? Not in private mode, unless it is the app the user picked."""
        self.store = store
        self._runner = runner
        self._predict = tier_predictor
        self._busy = busy_provider
        self._notify = notifier or _default_notifier
        self._clock = clock
        self._event_socket_path = event_socket_path
        self._every_window = every_window
        self._shares = shares
        self._newest = 0  # the highest number of a window when Doji began to look, 0 before that
        self._opened: set[int] = set()
        self._run_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._recent: dict[str, deque[float]] = {}
        self._queue: deque[tuple[str, dict[str, Any], str]] = deque()
        self._queue_cv = threading.Condition()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._file_seen: dict[str, set[str]] = {}
        self._file_pending: dict[str, dict[str, int]] = {}
        self.running_id: str | None = None
        self._last_run_end = 0.0
        self._idle = False
        self._idle_since = 0.0
        self._idle_fired: set[str] = set()
        self._notify_proc: subprocess.Popen | None = None

    @property
    def paused(self) -> bool:
        return self.store.paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self.store.set_paused(value)

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        windows = self._hypr_loop if self._every_window is None else self._windows_loop
        for target, name in ((self._worker_loop, "doji-automation-worker"), (self._tick_loop, "doji-automation-clock"), (windows, "doji-automation-windows"), (self._files_loop, "doji-automation-files"), (self._notify_loop, "doji-automation-notify")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        self._stop_notify_proc()
        with self._queue_cv:
            self._queue_cv.notify_all()
        threads = list(self._threads)
        self._threads.clear()
        me = threading.current_thread()
        for t in threads:
            if t is not me:
                t.join(timeout=2.0)

    @property
    def started(self) -> bool:
        return bool(self._threads)

    # -- triggers ---------------------------------------------------------

    def tick(self) -> int:
        """Queue every time-based automation that is due. Returns how many were queued."""
        now = self._clock()
        queued = 0
        for a in self.store.all():
            if a.enabled and a.trigger.get("type") in ("schedule", "every") and is_due(a, now):
                if self._enqueue(a.id, {}, "clock"):
                    queued += 1
        queued += self._check_idle(now)
        return queued

    # -- idle / return --------------------------------------------------

    @property
    def idle_state(self) -> dict[str, Any]:
        with self._state_lock:
            return {"idle": self._idle, "idleSince": self._idle_since if self._idle else None}

    def wants_idle(self) -> bool:
        """Whether any automation needs idle reports (the shell only watches idle when this is true)."""
        return any(a.enabled and a.trigger.get("type") in ("idle", "return") for a in self.store.all())

    def set_idle(self, idle: bool, idle_seconds: float = 0.0) -> int:
        """Record an idle report from the shell. Returns how many automations it queued."""
        now = self._clock()
        if idle:
            with self._state_lock:
                if not self._idle:
                    self._idle = True
                    self._idle_since = now - max(0.0, float(idle_seconds))
                    self._idle_fired = set()
                # Already idle (e.g. Doji's own input briefly ended it): keep the original start.
            return self._check_idle(now)
        with self._state_lock:
            if not self._idle:
                return 0
            if self.running_id is not None or now - self._last_run_end < SYNTHETIC_INPUT_SECONDS:
                return 0
            away = now - self._idle_since
            self._idle = False
            self._idle_fired = set()
        queued = 0
        for a in self.store.all():
            if a.enabled and a.trigger.get("type") == "return" and away >= int(a.trigger["minutes"]) * 60:
                if self._enqueue(a.id, {"away": f"{int(away // 60)} min"}, "return"):
                    queued += 1
        return queued

    def _check_idle(self, now: float) -> int:
        with self._state_lock:
            if not self._idle:
                return 0
            idle_for = now - self._idle_since
            fired = self._idle_fired
        queued = 0
        for a in self.store.all():
            if a.enabled and a.trigger.get("type") == "idle" and a.id not in fired and idle_for >= int(a.trigger["minutes"]) * 60:
                with self._state_lock:
                    self._idle_fired.add(a.id)
                if self._enqueue(a.id, {}, "idle"):
                    queued += 1
        return queued

    def handle_event(self, kind: str, variables: dict[str, str]) -> int:
        queued = 0
        if kind != "window_open":
            return 0
        for a in self.store.all():
            if a.enabled and a.trigger.get("type") == "window_open" and window_matches(a, variables.get("class", ""), variables.get("title", "")):
                if self._enqueue(a.id, variables, "window_open"):
                    queued += 1
        return queued

    def scan_files(self) -> int:
        """Poll watched folders. A file fires once, after it has kept the same size for one scan."""
        queued = 0
        live: set[str] = set()
        for a in self.store.all():
            if a.trigger.get("type") != "file_added":
                continue
            live.add(a.id)
            directory = a.trigger["dir"]
            try:
                entries = {e.name: e.stat().st_size for e in os.scandir(directory) if e.is_file(follow_symlinks=False)}
            except OSError:
                continue
            if a.id not in self._file_seen:
                # First look at this folder: what is already there is not "new".
                self._file_seen[a.id] = set(entries)
                self._file_pending[a.id] = {}
                continue
            seen, pending = self._file_seen[a.id], self._file_pending[a.id]
            seen &= set(entries)  # forget deleted files so a re-download fires again
            for name, size in entries.items():
                if name in seen:
                    continue
                if not file_matches(a.trigger, name):
                    seen.add(name)
                    continue
                if pending.get(name) == size:
                    del pending[name]
                    seen.add(name)
                    if a.enabled and self._enqueue(a.id, {"path": os.path.join(directory, name), "name": name, "dir": directory}, "file_added"):
                        queued += 1
                else:
                    pending[name] = size
            for name in list(pending):
                if name not in entries:
                    del pending[name]
        for stale in set(self._file_seen) - live:
            self._file_seen.pop(stale, None)
            self._file_pending.pop(stale, None)
        return queued

    def handle_notification(self, app: str, title: str, body: str) -> int:
        # Our own notifications never trigger automations.
        if app.strip().lower() == APP_NAME.lower():
            return 0  # never react to Doji's own notifications (no loops)
        queued = 0
        for a in self.store.all():
            if a.enabled and a.trigger.get("type") == "notification" and notification_matches(a.trigger, app, title, body):
                if self._enqueue(a.id, {"app": app, "title": title, "body": body[:500]}, "notification"):
                    queued += 1
        return queued

    def handle_hypr_line(self, line: str) -> int:
        parsed = parse_hypr_event(line)
        return self.handle_event(*parsed) if parsed else 0

    def look_for_windows(self) -> int:
        """Which windows opened since the last look. Returns how many automations it queued.

        A new window has a higher number than all before it. One with a lower number that comes up was already there: on
        another Space, or minimized."""
        assert self._every_window is not None
        seen = self._every_window()
        newest, windows = int(seen.get("newest") or 0), seen.get("windows") or []
        if not self._newest or not newest:
            self._newest = newest
            return 0
        queued = 0
        for window in windows:
            number = int(window["number"])
            if window.get("shown") and number > self._newest and number not in self._opened:
                self._opened.add(number)
                queued += self.handle_event("window_open", {
                    "address": hex(number), "workspace": "", "class": str(window.get("class") or ""), "title": str(window.get("title") or ""),
                })
        self._opened &= {int(window["number"]) for window in windows}
        return queued

    def _enqueue(self, automation_id: str, variables: dict[str, Any], source: str) -> bool:
        with self._queue_cv:
            if any(q[0] == automation_id and q[1] == variables for q in self._queue):
                return False
            if not variables and self.running_id == automation_id:
                return False
            self._queue.append((automation_id, variables, source))
            self._queue_cv.notify()
        return True

    def drain(self) -> list[dict[str, Any]]:
        """Run everything queued, in order, on the calling thread (used by tests and run-now)."""
        results = []
        while True:
            with self._queue_cv:
                if not self._queue:
                    return results
                item = self._queue.popleft()
            results.append(self.fire(*item))

    # -- firing -----------------------------------------------------------

    def gate(self, a: Automation, now: float, *, manual: bool = False) -> str | None:
        """Why this automation must not run now, or None if it may."""
        if manual:
            return None
        if self.paused:
            return "Automations are paused."
        if not a.enabled:
            return "Automation is disabled."
        if a.lastRunAt and now - a.lastRunAt < a.cooldownSeconds:
            return "Still in cooldown."
        with self._state_lock:
            recent = self._recent.setdefault(a.id, deque())
            while recent and now - recent[0] > 3600:
                recent.popleft()
            if len(recent) >= a.maxRunsPerHour:
                return f"Hit the limit of {a.maxRunsPerHour} runs per hour."
        return None

    def fire(self, automation_id: str, variables: dict[str, Any] | None = None, source: str = "clock", *, manual: bool = False) -> dict[str, Any]:
        a = self.store.get(automation_id)
        if a is None:
            return {"ok": False, "status": "missing", "summary": NO_SUCH_AUTOMATION}
        now = self._clock()
        reason = self.gate(a, now, manual=manual)
        if reason:
            return {"ok": False, "status": "skipped", "summary": reason, "automationId": a.id}

        rendered = render_prompt(a.prompt, variables or {})
        if a.trigger.get("type") == "file_added" and variables and "{path}" not in a.prompt and "{name}" not in a.prompt:
            # The agent needs to know which file the run is about: "open it" -> "open /…/a.pdf".
            rendered = attach_file_path(rendered, str(variables.get("path") or ""))
        payload = {"prompt": rendered, "source": "automation", "automationId": a.id, "unattended": True}
        # Words from an app the user doesn't share stay on this computer.
        private = bool(variables and _FROM_AN_APP.search(a.prompt)) and not self._shares(str(variables.get("class") or variables.get("app") or ""))
        if a.budget == "local_only" or private:
            payload["localOnly"] = True
            tier = self._predict({"prompt": rendered})
            if tier not in LOCAL_TIERS:
                msg = KEPT_PRIVATE if private else f'"{a.prompt}" needs the agent, and this automation may not use it. You can allow it in the control panel.'
                self.store.record_run(a.id, at=now, ok=False, result=msg, counted=False)
                if a.notify != "never":
                    self._notify("Doji skipped an automation", msg, urgency="normal")
                return {"ok": False, "status": "blocked", "summary": msg, "automationId": a.id, "tier": tier}

        with self._run_lock:
            waited = 0.0
            while not manual and self._busy() and waited < BUSY_WAIT_LIMIT_SECONDS and not self._stop.is_set():
                time.sleep(1.0)
                waited += 1.0
            with self._state_lock:
                self._recent.setdefault(a.id, deque()).append(now)
            self.running_id = a.id
            try:
                response = self._runner(payload)
            except Exception as exc:  # a broken run must not kill the worker thread
                response = {"ok": False, "status": "failed", "summary": f"Doji couldn't run this: {exc}"}
            finally:
                self.running_id = None
                self._last_run_end = self._clock()

        ok = bool(response.get("ok"))
        summary = str(response.get("summary") or ("Done." if ok else "Failed."))
        self.store.record_run(a.id, at=now, ok=ok, result=summary)
        if a.notify == "always" or (a.notify == "on_failure" and not ok and response.get("status") != "stopped"):
            self._notify(a.prompt[:80] if ok else f"Didn't work: {a.prompt[:80]}", summary, urgency="normal" if ok else "critical")
        return {
            "ok": ok,
            "status": response.get("status") or ("completed" if ok else "failed"),
            "summary": summary,
            "automationId": a.id,
            "source": source,
            "tier": response.get("tier"),
        }

    # -- threads ----------------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            with self._queue_cv:
                while not self._queue and not self._stop.is_set():
                    self._queue_cv.wait(timeout=5.0)
                if self._stop.is_set():
                    return
                item = self._queue.popleft()
            self.fire(*item)

    def _tick_loop(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception:
                pass

    def _files_loop(self) -> None:
        while not self._stop.wait(FILE_SCAN_SECONDS):
            try:
                self.scan_files()
            except Exception:
                pass

    def _wants_notifications(self) -> bool:
        return any(a.enabled and a.trigger.get("type") == "notification" for a in self.store.all())

    def _stop_notify_proc(self) -> None:
        proc, self._notify_proc = self._notify_proc, None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _notify_loop(self) -> None:
        """Watch Notify calls on the session bus, only while a notification automation exists."""
        busctl = shutil.which("busctl")
        if not busctl:
            return
        while not self._stop.is_set():
            if not self._wants_notifications():
                self._stop_notify_proc()
                if self._stop.wait(10.0):
                    return
                continue
            try:
                self._notify_proc = proc = subprocess.Popen(
                    [busctl, "--user", "monitor", "--json=short", "--match", NOTIFY_MATCH],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    text=True,
                )
            except OSError:
                return
            watcher = threading.Thread(target=self._notify_reaper, args=(proc,), daemon=True)
            watcher.start()
            assert proc.stdout is not None
            for line in proc.stdout:
                if self._stop.is_set():
                    break
                parsed = parse_notify_message(line)
                if parsed:
                    try:
                        self.handle_notification(parsed["app"], parsed["title"], parsed["body"])
                    except Exception:
                        pass
            self._stop_notify_proc()
            if self._stop.wait(5.0):
                return

    def _notify_reaper(self, proc: subprocess.Popen) -> None:
        # Ends the monitor when the last notification automation is removed or disabled.
        while proc.poll() is None and not self._stop.is_set():
            if not self._wants_notifications():
                if self._notify_proc is proc:
                    self._stop_notify_proc()
                return
            time.sleep(10.0)

    def _windows_loop(self) -> None:
        """Looks only while an automation waits for a window."""
        while not self._stop.wait(WINDOW_LOOK_SECONDS):
            if self.paused or not any(a.enabled and a.trigger.get("type") == "window_open" for a in self.store.all()):
                self._newest = 0
                self._opened.clear()
                continue
            try:
                self.look_for_windows()
            except Exception:
                pass

    def _hypr_loop(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            path = self._event_socket_path()
            if path is None:
                if self._stop.wait(30.0):
                    return
                continue
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.connect(str(path))
                    sock.settimeout(1.0)
                    backoff = 2.0
                    buf = b""
                    while not self._stop.is_set():
                        try:
                            chunk = sock.recv(4096)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buf += chunk
                        while b"\n" in buf:
                            raw, buf = buf.split(b"\n", 1)
                            try:
                                self.handle_hypr_line(raw.decode("utf-8", "replace"))
                            except Exception:
                                pass
            except OSError:
                pass
            if self._stop.wait(backoff):
                return
            backoff = min(backoff * 2, 60.0)


def _default_notifier(title: str, body: str, *, urgency: str = "normal") -> None:
    from ..linux.notifications import notify_desktop

    notify_desktop(title, body, urgency=urgency)


def automation_to_dict(a: Automation) -> dict[str, Any]:
    d = asdict(a)
    d["triggerSummary"] = describe_trigger(a.trigger)
    return d
