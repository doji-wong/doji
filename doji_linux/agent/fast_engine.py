"""The fast engine: one Codex conversation kept open for work on the screen.

Starting a coding agent for every request costs seconds. Here one `codex app-server` process and
one conversation stay ready, so a request starts with the model call itself. The model has no shell
and no files: it can only use Doji's own steps (screen_hands.py), or hand the request to the coding
agent when it needs more.

Signing in is Codex's own (`codex login`). Doji never reads or stores the login.
"""

from __future__ import annotations

import base64
import json
import queue
import shutil
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..branding import temp_root
from ..config import codex_home, sign_in_found
from .codex_app_server import AppServerError, CodexAppServer
from .screen_hands import ACT_TOOL, Look, ScreenHands

DEFAULT_MODEL = "gpt-6.1-terra"
EFFORT = "low"
# A conversation is kept for follow-ups ("now make it bold") until one of these is reached.
CONVERSATION_IDLE_SECONDS = 10 * 60
CONVERSATION_MAX_TOKENS = 60_000
# The process is closed after this long without a request.
PROCESS_IDLE_SECONDS = 15 * 60
# After a failed start, requests go straight to the coding agent for this long.
RETRY_SECONDS = 60.0
INTERRUPT_SECONDS = 3.0
MAX_CALLS = 40

# Codex features the engine has no use for. Each one left on adds text to every request.
_OFF = (
    "apps", "plugins", "skills", "multi_agent", "multi_agent_v2", "goals", "image_generation", "memories", "hooks",
    "browser_use", "browser_use_external", "browser_use_full_cdp_access", "computer_use", "in_app_browser",
    "code_mode_host", "tool_search", "tool_suggest", "shell_tool", "unified_exec", "view_image", "sleep_tool",
    "model_catalog_lookup", "model_catalog_in_context", "default_mode_request_user_input", "workspace_dependencies",
    "shell_snapshot", "remote_plugin", "plugin_sharing", "pets", "statsig_gates", "defer_async_user_messaging",
    "recommended_plugins", "mentions_v2", "auth_elicitation", "daemon_auto_start", "daemon_updates",
)

HAND_OFF_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "hand_off",
    "description": (
        "Give the whole request to Doji's coding agent, which has files, a shell and more time. Use it right away when "
        "the request needs reading or changing files, commands, code, long writing or research. Don't explain; just call it."
    ),
    "inputSchema": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]},
}


class EngineUnavailable(RuntimeError):
    """The engine can't take this request; nothing has been done on screen yet."""


class HandOff(RuntimeError):
    """The model asked for the coding agent."""

    def __init__(self, reason: str, steps_done: int = 0) -> None:
        super().__init__(reason)
        self.steps_done = steps_done


@dataclass
class FastResult:
    summary: str
    ok: bool = True
    usage: dict[str, int] = field(default_factory=dict)
    first_step_ms: float | None = None
    calls: int = 0
    # How long the model took each time, from the picture going in to its next steps coming out.
    think_ms: list[float] = field(default_factory=list)


@dataclass
class _Conversation:
    thread_id: str
    inbox: queue.Queue[dict[str, Any]]
    instructions: str
    model: str
    last_used: float
    busy: bool = False
    turns: int = 0
    context_tokens: int = 0
    total: dict[str, int] = field(default_factory=dict)


def signed_in() -> bool:
    return sign_in_found("codex")


def configured_mcp_servers(home: Path) -> list[str]:
    """Names of the MCP servers in the user's Codex config: the engine runs without them."""
    try:
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    servers = data.get("mcp_servers")
    return [str(name) for name in servers] if isinstance(servers, dict) else []


def slim_catalog(home: Path, model: str, out_dir: Path) -> Path | None:
    """A copy of Codex's entry for the model without its built-in tools (shell, patching, search).

    Doji's own steps are then the only tools the model sees, which also makes every request about
    14,000 tokens smaller. None when Codex hasn't saved its model list; the engine works without.
    """
    try:
        cache = json.loads((home / "models_cache.json").read_text(encoding="utf-8"))
        entry = next(dict(m) for m in cache["models"] if m.get("slug") == model)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
    entry.update(
        tool_mode=None, apply_patch_tool_type=None, shell_type="disabled", experimental_supported_tools=[],
        multi_agent_version=None, supports_search_tool=False,
    )
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "fast-engine-models.json"
        path.write_text(json.dumps({"models": [entry]}), encoding="utf-8")
    except OSError:
        return None
    return path


def picture_item(path: str) -> dict[str, Any]:
    data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    kind = "png" if path.endswith(".png") else "jpeg"
    return {"type": "inputImage", "imageUrl": f"data:image/{kind};base64,{data}"}


def plan_reading(limits: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Codex's plan windows as the usage ledger wants them."""
    out: dict[str, dict[str, Any]] = {}
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if not isinstance(window, dict) or not isinstance(window.get("usedPercent"), (int, float)):
            continue
        minutes = int(window.get("windowDurationMins") or (300 if key == "primary" else 10080))
        name = "five_hour" if minutes <= 24 * 60 else "seven_day"
        out[name] = {"utilization": float(window["usedPercent"]) / 100.0, "resetsAt": window.get("resetsAt") or 0}
    return out


class FastEngine:
    """Keeps the process and the current conversation, and runs requests in them."""

    def __init__(
        self,
        *,
        command: list[str] | None = None,
        server_factory: Callable[..., CodexAppServer] = CodexAppServer,
        clock: Callable[[], float] = time.monotonic,
        is_signed_in: Callable[[], bool] = signed_in,
        work_dir: Path | None = None,
    ) -> None:
        self._command = command
        self._factory = server_factory
        self._clock = clock
        self._signed_in = is_signed_in
        self._work_dir = work_dir
        self._lock = threading.RLock()
        self._server: CodexAppServer | None = None
        self._server_model = ""
        self._has_fast_lane = False
        self._conversation: _Conversation | None = None
        self._limits: dict[str, Any] = {}
        self._failed_at: float | None = None
        self.last_error = ""
        self.last_usage: dict[str, int] = {}
        self._last_used = clock()
        self._active = 0
        self._janitor: threading.Timer | None = None

    # -- state -------------------------------------------------------------------

    def installed(self) -> bool:
        return self._command is not None or shutil.which("codex") is not None

    def available(self) -> bool:
        """True when a request may go to the engine: Codex is here, signed in, and started last time."""
        if not self.installed() or not self._signed_in():
            return False
        return self._failed_at is None or self._clock() - self._failed_at > RETRY_SECONDS

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "installed": self.installed(),
                "signedIn": self._signed_in(),
                "available": self.available(),
                "running": bool(self._server and self._server.alive),
                "error": self.last_error,
            }

    def plan_limits(self) -> dict[str, dict[str, Any]]:
        return plan_reading(self._limits)

    def read_plan(self, start_with: str = "") -> dict[str, dict[str, Any]]:
        """Ask Codex what the plan says now; {} when it doesn't say. Asks no model, so it costs nothing.
        `start_with`: the model to start Codex with when it isn't running."""
        with self._lock:
            server = self._server if self._server is not None and self._server.alive else None
        try:
            if server is None:
                if not start_with or not self.available():
                    return {}
                server = self._ensure_server(start_with)
                self._last_used = self._clock()
                self._schedule_close()
            limits = server.request("account/rateLimits/read", {"excludeResetCreditDetails": True}, timeout=8.0).get("rateLimits")
        except (AppServerError, EngineUnavailable):
            return {}
        return plan_reading(limits) if isinstance(limits, dict) else {}

    def new_conversation(self) -> None:
        """Forget what was said so far; the next request starts a new conversation."""
        with self._lock:
            if self._conversation is not None and not self._conversation.busy:
                if self._server is not None:
                    self._server.drop_thread(self._conversation.thread_id)
                self._conversation = None

    def close(self) -> None:
        with self._lock:
            server, self._server, self._conversation = self._server, None, None
            if self._janitor is not None:
                self._janitor.cancel()
                self._janitor = None
        if server is not None:
            server.close()

    def _schedule_close(self) -> None:
        with self._lock:
            if self._janitor is not None:
                self._janitor.cancel()
            self._janitor = threading.Timer(PROCESS_IDLE_SECONDS, self._close_if_idle)
            self._janitor.daemon = True
            self._janitor.start()

    def _close_if_idle(self) -> None:
        with self._lock:
            if self._active or self._clock() - self._last_used < PROCESS_IDLE_SECONDS - 1:
                self._schedule_close()
                return
        self.close()

    # -- process and conversation ---------------------------------------------------

    def _ensure_server(self, model: str) -> CodexAppServer:
        with self._lock:
            if self._server is not None and self._server.alive and self._server_model == model:
                return self._server
            if self._server is not None and self._server.alive and self._active > 1:
                raise EngineUnavailable("The fast engine is busy with another model.")
            if self._server is not None:
                self._server.close()
                self._server = self._conversation = None
            command = self._command or [shutil.which("codex") or "codex", "app-server"]
            work = self._work_dir or temp_root() / "fast-engine"
            work.mkdir(parents=True, exist_ok=True)
            catalog = slim_catalog(codex_home(), model, work)
            attempts = [["-c", f'model_catalog_json="{catalog}"']] if catalog else []
            error = ""
            for extra in [*attempts, []]:
                server = self._factory([*command, *extra], cwd=str(work))
                try:
                    server.start()
                except AppServerError as exc:
                    error = f"{exc} {server.stderr_tail}".strip()
                    server.close()
                    continue
                server.listen(self._on_notice)
                self._server, self._server_model = server, model
                self._has_fast_lane = self._on_chatgpt_plan(server)
                self._failed_at, self.last_error = None, ""
                return server
            self._failed_at, self.last_error = self._clock(), error[:300]
            raise EngineUnavailable(error[:300] or "Codex didn't start.")

    @staticmethod
    def _on_chatgpt_plan(server: CodexAppServer) -> bool:
        """The faster lane is part of a ChatGPT plan; with an API key it would cost extra money."""
        try:
            account = server.request("account/read", {}, timeout=5.0).get("account")
        except AppServerError:
            return False
        return isinstance(account, dict) and account.get("type") == "chatgpt"

    def _on_notice(self, message: dict[str, Any]) -> None:
        if message.get("method") == "account/rateLimits/updated":
            limits = (message.get("params") or {}).get("rateLimits")
            if isinstance(limits, dict):
                self._limits = {**self._limits, **{k: v for k, v in limits.items() if v is not None}}

    def _open_conversation(self, server: CodexAppServer, instructions: str, model: str) -> _Conversation:
        home = codex_home()
        params = {
            "model": model,
            "cwd": str(self._work_dir or temp_root() / "fast-engine"),
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "environments": [],
            "dynamicTools": [ACT_TOOL, HAND_OFF_TOOL],
            "baseInstructions": instructions,
            "config": {
                "web_search": "disabled",
                "features": {name: False for name in _OFF},
                "include_apply_patch_tool": False,
                "tools": {"view_image": False},
                "mcp_servers": {name: {"enabled": False} for name in configured_mcp_servers(home)},
            },
        }
        reply = server.request("thread/start", params)
        thread_id = str((reply.get("thread") or {}).get("id") or "")
        if not thread_id:
            raise AppServerError("Codex didn't open a conversation.")
        return _Conversation(thread_id, server.thread_queue(thread_id), instructions, model, self._clock())

    def _take_conversation(self, instructions: str, model: str, fresh: bool) -> tuple[CodexAppServer, _Conversation]:
        with self._lock:
            server = self._ensure_server(model)
            conv = self._conversation
            usable = (
                conv is not None
                and not conv.busy
                and conv.instructions == instructions
                and conv.model == model
                and not (fresh and conv.turns)
                and conv.context_tokens < CONVERSATION_MAX_TOKENS
                and (conv.turns == 0 or self._clock() - conv.last_used < CONVERSATION_IDLE_SECONDS)
            )
            if not usable:
                # A conversation another run is using stays with that run; this one gets its own.
                if conv is not None and not conv.busy:
                    server.drop_thread(conv.thread_id)
                conv = self._open_conversation(server, instructions, model)
                self._conversation = conv
            assert conv is not None
            conv.busy = True
            return server, conv

    def warm(self, instructions: str, model: str = DEFAULT_MODEL) -> bool:
        """Get ready before the request comes (called when the user opens Doji)."""
        if not self.available():
            return False
        with self._lock:
            if self._active and self._server_model != model:
                return False  # Codex starts again for another model, which would end what runs now
            try:
                _server, conv = self._take_conversation(instructions, model, fresh=False)
            except (AppServerError, EngineUnavailable) as exc:
                self.last_error = str(exc)[:300]
                return False
            conv.busy = False
            self._last_used = self._clock()
        self._schedule_close()
        return True

    # -- one request ------------------------------------------------------------------

    def run(
        self,
        request: str,
        hands: ScreenHands | None,
        *,
        instructions: str,
        model: str = DEFAULT_MODEL,
        pictures: list[str] | None = None,
        fresh: bool = False,
        fast_lane: bool = False,
        max_calls: int = MAX_CALLS,
        stopped: Callable[[], bool] = lambda: False,
        alive: Callable[[], None] = lambda: None,
        on_text: Callable[[str], None] | None = None,
        on_ready: Callable[[], None] = lambda: None,
    ) -> FastResult:
        """Run one request to its final answer. `hands` None means: don't act, only answer.
        `on_ready` is called when Codex is up, just before it gets the request.
        `fast_lane` asks for quicker replies at a higher price in plan usage (ChatGPT plans only).

        Raises EngineUnavailable when nothing was done yet and another agent can take over, and
        HandOff when the model asks for the coding agent.
        """
        with self._lock:
            self._active += 1
        conv: _Conversation | None = None
        try:
            try:
                server, conv = self._take_conversation(instructions, model, fresh)
                while not conv.inbox.empty():
                    conv.inbox.get_nowait()
                items: list[dict[str, Any]] = [{"type": "localImage", "path": p} for p in pictures or []]
                items.append({"type": "text", "text": request})
                on_ready()
                started = self._clock()
                turn = server.request("turn/start", {
                    "threadId": conv.thread_id, "effort": EFFORT, "input": items,
                    "serviceTier": "priority" if fast_lane and self._has_fast_lane else None,
                })
            except AppServerError as exc:
                self._failed_at, self.last_error = self._clock(), str(exc)[:300]
                raise EngineUnavailable(str(exc)) from exc
            turn_id = str((turn.get("turn") or {}).get("id") or "")
            return self._follow(server, conv, turn_id, hands, started, max_calls, stopped, alive, on_text)
        finally:
            with self._lock:
                self._active -= 1
                self._last_used = self._clock()
                if conv is not None:
                    conv.busy = False
                    conv.turns += 1
                    conv.last_used = self._last_used
            self._schedule_close()

    def _follow(
        self,
        server: CodexAppServer,
        conv: _Conversation,
        turn_id: str,
        hands: ScreenHands | None,
        started: float,
        max_calls: int,
        stopped: Callable[[], bool],
        alive: Callable[[], None],
        on_text: Callable[[str], None] | None,
    ) -> FastResult:
        result = FastResult(summary="")
        before = dict(conv.total)
        texts: dict[str, str] = {}  # message id -> text; the last one is the answer
        error = ""
        asked_at = started
        limit, turns = max_calls, 0
        self.last_usage = {}
        while True:
            if stopped():
                self._interrupt(server, conv, turn_id)
                result.ok = False
                break
            try:
                message = conv.inbox.get(timeout=0.05)
            except queue.Empty:
                continue
            alive()
            method = message.get("method")
            params = message.get("params") or {}
            if method == "doji/closed":
                self._forget(conv)
                error = "Codex stopped in the middle of the request."
                result.ok = False
                break
            if params.get("turnId") not in (None, "", turn_id):
                continue  # left over from an interrupted request
            if method == "item/tool/call":
                result.think_ms.append(round((self._clock() - asked_at) * 1000.0, 1))
                if result.first_step_ms is None:
                    result.first_step_ms = result.think_ms[0]
                result.calls += 1
                if params.get("tool") == "hand_off":
                    self._interrupt(server, conv, turn_id)
                    self.last_usage = self._usage_since(conv, before)
                    raise HandOff(str((params.get("arguments") or {}).get("reason") or ""), hands.steps_done if hands else 0)
                look = self._answer_call(params, hands, over_limit=result.calls > limit)
                if hands is not None and hands.turns != turns:  # a game: the limit is for each turn
                    limit, turns = result.calls + max_calls, hands.turns
                if stopped():
                    continue
                self._reply(server, message["id"], look)
                asked_at = self._clock()
            elif method == "item/agentMessage/delta":
                key = str(params.get("itemId") or "")
                texts[key] = texts.pop(key, "") + str(params.get("delta") or "")
                if on_text is not None:
                    on_text(texts[key])
            elif method == "item/completed":
                item = params.get("item") or {}
                if item.get("type") == "agentMessage" and str(item.get("text") or "").strip():
                    texts.pop(str(item.get("id") or ""), None)
                    texts[str(item.get("id") or "")] = str(item["text"])
            elif method == "thread/tokenUsage/updated":
                usage = params.get("tokenUsage") or {}
                conv.total = {k: int(v) for k, v in (usage.get("total") or {}).items() if isinstance(v, (int, float))}
                conv.context_tokens = int((usage.get("last") or {}).get("inputTokens") or conv.context_tokens)
            elif method == "error" and not params.get("willRetry"):
                error = str((params.get("error") or {}).get("message") or "")
            elif method == "turn/completed":
                turn = params.get("turn") or {}
                if turn.get("status") == "failed":
                    error = str((turn.get("error") or {}).get("message") or error or "the model gave no answer")
                    result.ok = False
                break
        result.usage = self.last_usage = self._usage_since(conv, before)
        if error and not result.ok:
            if hands is None or hands.steps_done == 0:
                raise EngineUnavailable(error)
            result.summary = f"Stopped partway: {error}"
            return result
        result.summary = (list(texts.values())[-1] if texts else "").strip()
        return result

    @staticmethod
    def _usage_since(conv: _Conversation, before: dict[str, int]) -> dict[str, int]:
        names = (
            ("input_tokens", "inputTokens"), ("cached_input_tokens", "cachedInputTokens"),
            ("output_tokens", "outputTokens"), ("reasoning_output_tokens", "reasoningOutputTokens"),
        )
        return {name: max(0, conv.total.get(key, 0) - before.get(key, 0)) for name, key in names}

    @staticmethod
    def _answer_call(params: dict[str, Any], hands: ScreenHands | None, over_limit: bool) -> Look:
        if hands is None:
            return Look("This is planning only: nothing may be done on screen. Answer in words.", None)
        if over_limit:
            return Look("That's the most steps one request may take. Stop now and tell the user what is done and what isn't.", None)
        if params.get("tool") != "act":
            return Look(f"There is no tool called {params.get('tool')}.", None)
        return hands.act((params.get("arguments") or {}).get("steps"))

    @staticmethod
    def _reply(server: CodexAppServer, request_id: Any, look: Look) -> None:
        items: list[dict[str, Any]] = [{"type": "inputText", "text": look.text}]
        if look.view is not None:
            try:
                items.append(picture_item(look.view.path))
            except OSError:
                items[0]["text"] += "\nThe picture failed. Use look to try again."
        try:
            server.reply(request_id, {"contentItems": items, "success": True})
        except AppServerError:
            pass  # the closed process is noticed on the next message

    def _interrupt(self, server: CodexAppServer, conv: _Conversation, turn_id: str) -> None:
        """Stop the model and wait briefly for it to say so; otherwise give up on the conversation."""
        try:
            server.request("turn/interrupt", {"threadId": conv.thread_id, "turnId": turn_id}, timeout=INTERRUPT_SECONDS)
            deadline = time.monotonic() + INTERRUPT_SECONDS
            while time.monotonic() < deadline:
                message = conv.inbox.get(timeout=INTERRUPT_SECONDS)
                if message.get("method") in ("turn/completed", "doji/closed"):
                    return
        except (AppServerError, queue.Empty):
            pass
        self._forget(conv)

    def _forget(self, conv: _Conversation) -> None:
        with self._lock:
            if self._conversation is conv:
                self._conversation = None
            if self._server is not None:
                self._server.drop_thread(conv.thread_id)
