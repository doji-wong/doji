"""Stands in for the Codex app server in tests: each turn plays a short script."""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

from doji_linux.agent.codex_app_server import CLOSED, AppServerError

# One script line per turn: ("act", [steps]), ("hand_off", reason), ("say", text), ("wait",),
# ("die",), ("fail", message) or ("usage", input, output). A turn ends after its last line.
Script = list[list[tuple[Any, ...]]]


class FakeCodex:
    """Create with a script, then pass `factory` to FastEngine."""

    def __init__(self, *turns: list[tuple[Any, ...]], fail_start: bool = False, account: dict[str, Any] | None = None) -> None:
        self.turns: Script = list(turns)
        self.account = account
        self.fail_start = fail_start
        self.servers: list[FakeServer] = []
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.plan: list[int] = []  # percent used of both plan windows, one for each time it is read; the last one stays
        self.answers: list[dict[str, Any]] = []  # what the tool calls got back

    def factory(self, command: list[str], **_kwargs: Any) -> FakeServer:
        server = FakeServer(self, command)
        self.servers.append(server)
        return server

    def asked(self, method: str) -> list[dict[str, Any]]:
        return [params for name, params in self.requests if name == method]


class FakeServer:
    def __init__(self, codex: FakeCodex, command: list[str]) -> None:
        self.codex = codex
        self.command = command
        self.alive = False
        self.stderr_tail = ""
        self.queues: dict[str, queue.Queue[dict[str, Any]]] = {}
        self.replies: queue.Queue[dict[str, Any]] = queue.Queue()
        self.interrupted = threading.Event()
        self.listeners: list[Callable[[dict[str, Any]], None]] = []
        self.threads = 0
        self.count = 0

    def start(self, timeout: float = 15.0) -> dict[str, Any]:
        if self.codex.fail_start:
            raise AppServerError("Could not start Codex: no such file")
        self.alive = True
        return {}

    def close(self) -> None:
        self.alive = False
        for q in self.queues.values():
            q.put(CLOSED)

    def listen(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self.listeners.append(callback)

    def thread_queue(self, thread_id: str) -> queue.Queue[dict[str, Any]]:
        return self.queues.setdefault(thread_id, queue.Queue())

    def drop_thread(self, thread_id: str) -> None:
        self.queues.pop(thread_id, None)

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        self.codex.requests.append((method, params or {}))
        if not self.alive:
            raise AppServerError("Codex isn't running.")
        if method == "account/read":
            return {"account": self.codex.account}
        if method == "account/rateLimits/read" and self.codex.plan:
            used = self.codex.plan.pop(0) if len(self.codex.plan) > 1 else self.codex.plan[0]
            return {"rateLimits": {"primary": {"usedPercent": used, "windowDurationMins": 300, "resetsAt": 1_800_000_000},
                                   "secondary": {"usedPercent": used, "windowDurationMins": 10080, "resetsAt": 1_800_500_000}}}
        if method == "thread/start":
            self.threads += 1
            return {"thread": {"id": f"thread-{self.threads}"}}
        if method == "turn/start":
            self.count += 1
            self.interrupted.clear()
            script = self.codex.turns.pop(0)
            thread, turn = str((params or {})["threadId"]), f"turn-{self.count}"
            threading.Thread(target=self._play, args=(script, self.queues[thread], turn), daemon=True).start()
            return {"turn": {"id": turn}}
        if method == "turn/interrupt":
            self.interrupted.set()
        return {}

    def reply(self, request_id: Any, result: dict[str, Any]) -> None:
        self.codex.answers.append(result)
        self.replies.put(result)

    def _play(self, script: list[tuple[Any, ...]], out: queue.Queue[dict[str, Any]], turn: str) -> None:
        def send(method: str, request_id: int | None = None, **params: Any) -> None:
            message: dict[str, Any] = {"method": method, "params": {"turnId": turn, **params}}
            if request_id is not None:
                message["id"] = request_id
            out.put(message)

        status: dict[str, Any] = {"id": turn, "status": "completed"}
        for number, (what, *rest) in enumerate(script, 1):
            if what in ("act", "hand_off"):
                arguments = {"steps": rest[0]} if what == "act" else {"reason": rest[0]}
                send("item/tool/call", request_id=number, tool=what, arguments=arguments)
                while not self.interrupted.is_set():
                    try:
                        self.replies.get(timeout=0.02)
                        break
                    except queue.Empty:
                        continue
            elif what == "say":
                send("item/agentMessage/delta", itemId=f"m{number}", delta=rest[0][:4])
                send("item/completed", item={"type": "agentMessage", "id": f"m{number}", "text": rest[0]})
            elif what == "usage":
                total = {"inputTokens": rest[0], "cachedInputTokens": 0, "outputTokens": rest[1], "reasoningOutputTokens": 0}
                send("thread/tokenUsage/updated", tokenUsage={"total": total, "last": {"inputTokens": rest[0]}})
            elif what == "wait":
                self.interrupted.wait(5.0)
            elif what == "die":
                self.close()
                return
            elif what == "fail":
                status = {"id": turn, "status": "failed", "error": {"message": rest[0]}}
            if self.interrupted.is_set():
                status = {"id": turn, "status": "interrupted"}
                break
        send("turn/completed", turn=status)
