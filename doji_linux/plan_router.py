"""Which plan pays for a job: the one the user chose, or another one with more room.

A plan has a 5-hour and a weekly limit, and the fuller one counts. The readings come from the usage ledger (plan_limits.py).
Without a recent reading of both plans nothing moves: the user's choice stands.

Settings ("planChoice"): "most" looks for the plan with the most room, "low" only when the chosen one is nearly used up,
"mine" never moves.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Iterable

from .config import AGENT_NAMES, DojiSettings

# Moving costs something (another agent, another way of working), so a little more room isn't worth it.
WORTH_IT = 0.15
NEARLY_USED = 0.10      # "low" moves at this much room
WORTH_GOING_TO = 0.20   # and only to a plan with at least this much
STAY_UNTIL = 0.03       # in the middle of a conversation
FRESH_SECONDS = 2 * 3600

# What an agent says when its plan is used up.
_USED_UP = (
    "usage limit", "hit your limit", "limit reached", "limit will reset", "quota exceeded", "exceeded your current quota", "resource_exhausted",
    "out of credits", "out of extra usage", "insufficient_quota", "reached your weekly limit", "reached your 5-hour limit",
)


@dataclass(frozen=True)
class Move:
    agent: str
    why: str   # for the user, on the answer card


def used_up(message: str) -> bool:
    low = message.lower()
    return any(words in low for words in _USED_UP)


def room(entry: Any, now: float | None = None) -> float | None:
    """How much of a plan is left (0 to 1), or None when that isn't known well enough."""
    now = now or time.time()
    windows = entry.get("windows") if isinstance(entry, dict) else None
    if not isinstance(windows, dict) or not windows or now - float(entry.get("updatedAt") or 0) > FRESH_SECONDS:
        return None
    used = [0.0 if 0 < float(w.get("resetsAt") or 0) <= now else float(w.get("utilization") or 0.0) for w in windows.values() if isinstance(w, dict)]
    return max(0.0, 1.0 - max(used)) if used else None


def choose(
    chosen: str, others: Iterable[str], limits: dict[str, Any], how: str, *, talking: bool = False, now: float | None = None
) -> Move | None:
    """Another agent for this job, or None to stay with the chosen one. `talking`: it goes on with what that agent did."""
    mine = room(limits.get(chosen), now)
    if how == "mine" or mine is None:
        return None
    rooms = {agent: left for agent in others if agent != chosen and (left := room(limits.get(agent), now)) is not None}
    if not rooms:
        return None
    best = max(rooms, key=lambda agent: rooms[agent])
    if talking:
        go = mine <= STAY_UNTIL and rooms[best] >= WORTH_GOING_TO
    elif how == "low":
        go = mine <= NEARLY_USED and rooms[best] >= WORTH_GOING_TO
    else:
        go = rooms[best] - mine >= WORTH_IT
    if not go:
        return None
    names = AGENT_NAMES.get(best, best), AGENT_NAMES.get(chosen, chosen)
    return Move(best, f"{names[0]} did this: its plan is {_used(rooms[best])} used, {names[1]}'s {_used(mine)}.")


def _used(left: float) -> str:
    return f"{round((1.0 - left) * 100)}%"


def model_for(agent: str, tier: str, settings: DojiSettings) -> str:
    """The model for an agent that steps in: one the user chose for it, the closest kind of work first. A short job starts small."""
    short = [(settings.quickAgent or settings.codingAgent, settings.quickModel)]
    big = [(settings.codingAgent, settings.codingAgentModel), (settings.screenAgent, settings.screenModel)]
    for who, model in short + big if tier != "task" else big:
        if who == agent and model:
            return model
    if tier == "task":
        return ""
    return {"claude": "haiku", "codex": settings.fastModel}.get(agent, "")
