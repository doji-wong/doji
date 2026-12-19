"""Which models the user can pick for Doji's work, for the lists in the settings.

Codex keeps its list in a file. Antigravity and opencode only say it when asked, which takes seconds, so they are asked
on a thread and the settings show the list once it is there. Claude Code has no list, only names for its newest models.
An empty list means Doji doesn't know: then the settings only offer that agent with its default.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import codex_home, detect_coding_agents

CLAUDE = (("fable", "Fable"), ("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku"))
ASKED = ("agy", "opencode")
ASK_SECONDS = 20.0
# Ask again after this long; after a failure sooner.
KEEP_SECONDS = 6 * 3600.0
RETRY_SECONDS = 5 * 60.0

Model = dict[str, str]


def codex_models(path: Path) -> list[Model]:
    """The models Codex offers for the user's plan that can see pictures: Doji sends them one with nearly every request."""
    try:
        models = json.loads(path.read_text(encoding="utf-8"))["models"]
        return [
            {"value": str(m["slug"]), "label": str(m.get("display_name") or m["slug"])}
            for m in models
            if m.get("visibility") == "list" and "image" in (m.get("input_modalities") or ["image"])
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def read_list(text: str) -> list[Model]:
    """What `agy models` and `opencode models` print: a name on each line, and for some a tab and how to show it."""
    found = []
    for line in text.splitlines():
        value, _, label = (part.strip() for part in line.partition("\t"))
        if value and " " not in value and not value.endswith(("...", ":")):
            found.append({"value": value, "label": label or value.removeprefix("opencode/")})
    return found


def ask(agent: str) -> list[Model]:
    binary = shutil.which(agent)
    if binary is None:
        return []
    try:
        done = subprocess.run([binary, "models"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=ASK_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return read_list(done.stdout) if done.returncode == 0 else []


class ModelLists:
    """Keeps the lists. `changed` is called when one has arrived."""

    def __init__(
        self, changed: Callable[[], Any] = lambda: None, *, ask: Callable[[str], list[Model]] = ask, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._changed = changed
        self._ask = ask
        self._clock = clock
        self._lock = threading.Lock()
        self._codex: tuple[float, list[Model]] = (-1.0, [])
        self._lists: dict[str, list[Model]] = {}
        self._asked_at: dict[str, float] = {}

    def all(self) -> dict[str, list[Model]]:
        """The models of every agent on this computer."""
        return {str(a["id"]): self.of(str(a["id"])) for a in detect_coding_agents() if a["available"]}

    def codex(self) -> list[Model]:
        path = codex_home() / "models_cache.json"
        try:
            written = path.stat().st_mtime
        except OSError:
            return []
        with self._lock:
            if self._codex[0] != written:
                self._codex = (written, codex_models(path))
            return list(self._codex[1])

    def of(self, agent: str) -> list[Model]:
        """What is known now; a missing list is asked for and comes later."""
        if agent == "claude":
            return [{"value": value, "label": label} for value, label in CLAUDE]
        if agent == "codex":
            return self.codex()
        if agent not in ASKED:
            return []
        with self._lock:
            known, asked, now = self._lists.get(agent, []), self._asked_at.get(agent), self._clock()
            if asked is None or now - asked > (KEEP_SECONDS if known else RETRY_SECONDS):
                self._asked_at[agent] = now
                threading.Thread(target=self._fetch, args=(agent,), name="doji-models", daemon=True).start()
            return list(known)

    def _fetch(self, agent: str) -> None:
        found = self._ask(agent)
        with self._lock:
            new = bool(found) and found != self._lists.get(agent)
            if new:
                self._lists[agent] = found
        if new:
            self._changed()
