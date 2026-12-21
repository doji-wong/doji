"""Runs a request through the user's coding agent (claude, agy, codex, opencode), or through an OpenAI-compatible API."""

from __future__ import annotations

import json
import re
import os
import shutil
import statistics
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from ..branding import CONTRACT_VERSION, REPO_ROOT
from ..config import ADD_AGENT, AGENT_NAMES, AGENT_SIGN_IN, DojiSettings, agent_signed_in, detect_coding_agents, sign_in_found
from ..desktop_service import DesktopService
from .. import plan_limits, plan_router
from ..file_undo import FileJob, FileKeeper
from ..guard_hook import hook_settings
from ..private_mode import agent_environment
from ..run_gate import RunGate
from ..usage_ledger import UsageAccumulator, UsageLedger
from .classifier import asks_to_be_shown, asks_to_play, classify_tier, is_bare_reply, is_follow_up_reply, needs_visual_context, wants_screen
from .fast_engine import EngineUnavailable, FastEngine, HandOff
from .prompt_library import PromptLibrary
from .screen_context import prompt_block as screen_context_prompt_block
from .screen_hands import ScreenHands

_NETWORK_ERROR_MARKERS = (
    "eai_again",
    "enotfound",
    "temporary failure in name resolution",
    "name or service not known",
    "network is unreachable",
    "no route to host",
    "could not resolve host",
    "failed to connect",
    "tls handshake timeout",
    "dial tcp",
    "offline",
)


# What an agent says when the user has to sign in, for the first time or again.
_SIGN_IN_MARKERS = (
    "run /login",
    "not logged in",
    "authentication failed",
    "authentication_error",
    "failed to authenticate",
    "token has expired",
    "invalid api key",
)

NO_AGENT = f"Doji needs an agent for this, and there is none on this computer. Run this in a terminal: {ADD_AGENT}"


def _why_it_failed(agent: str, message: str) -> str:
    name, low = AGENT_NAMES.get(agent, agent), message.lower()
    if any(marker in low for marker in _SIGN_IN_MARKERS) or agent_signed_in(agent) is False:
        return f"{name} isn't signed in. Run this in a terminal: {AGENT_SIGN_IN[agent]}"
    if "deactivated_workspace" in low:
        return f"{name} is signed in to a ChatGPT workspace that was closed. Sign in with another account. Run this in a terminal: {AGENT_SIGN_IN[agent]}"
    return f"{name} couldn't finish this: {message}"


def _duration(seconds: int) -> str:
    for size, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
        if seconds >= size and seconds % size == 0:
            count = seconds // size
            return f"{count} {unit}{'' if count == 1 else 's'}"
    return f"{seconds} seconds"


@dataclass(frozen=True)
class _Instead:
    """Who goes on with a job, and why."""

    agent: str
    model: str
    fast: bool
    why: str
    told: str   # added to the request
    tier: str = ""   # when the job turned out to be a bigger kind
    moved_from: str = ""


def _done_so_far(steps: list[dict[str, Any]]) -> str:
    done = "; ".join(str(s.get("request") or s.get("summary") or "")[:200] for s in steps if s.get("ok"))[:1500]
    return f"\n\nAnother agent began with this and had to stop. Its steps: {done}. Look at what is done already, then finish it." if done else ""


def sign_in_seen(agent: str) -> bool:
    return agent == "agy" or sign_in_found(agent)


def _looks_like_network_error(message: str) -> bool:
    low = (message or "").lower()
    return any(marker in low for marker in _NETWORK_ERROR_MARKERS)


def has_default_network_route(route_table_path: Path | None = None) -> bool:
    """Fast (<0.2ms) Linux check for an active default route in /proc/net/route.

    Returns True if a default gateway exists or if the route table cannot be read (fail-open).
    """
    path = route_table_path or Path("/proc/net/route")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return True
    if len(lines) <= 1:
        return False
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        dest = parts[1]
        try:
            flags = int(parts[3], 16)
        except ValueError:
            continue
        # RTF_UP (0x1) | RTF_GATEWAY (0x2) on destination 0.0.0.0
        if dest == "00000000" and (flags & 0x3) == 0x3:
            return True
    return False


def discover_local_api_target(settings: DojiSettings, timeout: float = 0.45) -> tuple[str, str] | None:
    """Probe a local OpenAI-compatible/Ollama server (127.0.0.1) and return (base_url, model_id) if ready."""
    base = (settings.apiBaseURL or "http://127.0.0.1:11434/v1").strip().rstrip("/")
    if not any(host in base for host in ("127.0.0.1", "localhost", "[::1]")):
        return None
    url = base if base.endswith("/models") else f"{base}/models"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if settings.apiModel:
        return base, settings.apiModel
    models = data.get("data") if isinstance(data, dict) else None
    if isinstance(models, list):
        for entry in models:
            if isinstance(entry, dict) and entry.get("id"):
                return base, str(entry["id"])
    return None


@dataclass(frozen=True)
class TierProfile:
    """Per-tier run budget: how long the CLI may run, whether to resume the session, which agent, model and effort."""

    tier: str
    timeout: int
    resume: bool
    model: str
    effort: str = ""
    inactivity_timeout: int = 0
    agent: str = ""

    @property
    def agy_effort(self) -> str:
        """Antigravity's models have the effort in their name ("gemini-pro-high"), and that is what the user chose."""
        return "" if self.model.endswith(("-low", "-medium", "-high", "-xhigh")) else self.effort


# A short reply ("yes", "the second one") this soon after a task continues that task's session.
FOLLOW_UP_WINDOW_SECONDS = 600
PLANS_FRESH_SECONDS = 60.0
USED_UP_SECONDS = 1800.0
_USED_UP_NOTE = "{best} did this, because {chosen}'s plan is used up."
FILES_BACK = "put the files back"
ABOUT_FILES = re.compile(r"\b(?:files?|folders?|director(?:y|ies)|rename|downloads?|documents?|trash|pdfs?|zip|unzip|extract)\b", re.IGNORECASE)
# A small model passes a job on with this word, before it has changed anything.
NEEDS_MORE = "NEEDS_MORE"
ASK_FOR_MORE = (
    "\n\nIf you see right away that this is a long or difficult job (several files to work through, real programming, research), "
    f"change nothing and reply with only the word {NEEDS_MORE}: a stronger model then does it. Anything short you do yourself."
)

# Warm persistent stream-json worker recycling limits for quick/answer turns.
WARM_WORKER_MAX_TURNS = 12
WARM_WORKER_IDLE_SECONDS = 600


class _WarmWorkerBroken(Exception):
    """Internal signal that a warm CLI worker exited unexpectedly; caller falls back to one-shot."""


@dataclass
class _WarmAgyWorker:
    """Long-lived `agy --input-format stream-json --output-format stream-json` process for fast turns."""

    key: tuple[str, ...]
    proc: subprocess.Popen
    turns: int = 0
    last_used_at: float = 0.0
    in_use: bool = False
    stderr_tail: list[str] | None = None


def codex_sandbox_args(safety_mode: str) -> list[str]:
    """Map Doji's safetyMode onto Codex's OS-level sandbox.

    unrestricted -> no sandbox. Otherwise shell commands may write only inside the workspace
    (and /tmp); network stays on because Doji's own HTTP API on 127.0.0.1 needs it.
    Uses `-c sandbox_mode=...` because `codex exec resume` has no `-s` flag.
    """
    if safety_mode == "unrestricted":
        return ["-c", 'sandbox_mode="danger-full-access"']
    return ["-c", 'sandbox_mode="workspace-write"', "-c", "sandbox_workspace_write.network_access=true"]


@dataclass
class _RunState:
    """Mutable state of one agent run. Runs are independent: Stop or a timeout touches only its own."""

    proc: subprocess.Popen | None = None
    cancelled: bool = False
    timed_out: bool = False
    timeout_reason: str = ""
    started_at: float = 0.0
    last_activity_at: float = 0.0
    prompt: str = ""
    tier: str = ""


# A run whose time is up while the user has it paused gets this much longer, again and again.
PAUSED_EXTRA_SECONDS = 30.0

PLAN_ONLY_PROMPT = """PLAN ONLY. Do not change anything yet: no clicks, typing, key presses, window moves, \
launches, file writes or shell commands that modify state. You may look (observe the desktop, read windows, \
list apps and windows) to make the plan concrete.

The user will review your plan before anything runs. Reply with ONLY a numbered list of the concrete \
desktop steps you would take, at most 8, one short line each, naming the app, window, text or key involved. \
List only steps that change something or that the user would notice; leave out looking, reading or \
checking steps (observing the screen, reading a window's state) and don't name internal tools. Mark a step with "(can't undo)" if it types text, sends something, deletes or closes something, or \
otherwise can't be put back. No preamble and no closing remarks.

Task: {task}"""

_PLAN_LINE_RE = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+(.+?)\s*$")


def parse_plan_steps(text: str, limit: int = 8) -> list[dict[str, Any]]:
    """Numbered (or bulleted) lines of an agent's plan; falls back to non-empty lines."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    picked = [m.group(1) for ln in lines if (m := _PLAN_LINE_RE.match(ln))] or [ln.strip() for ln in lines]
    steps = []
    for raw in picked[:limit]:
        clean = raw.strip().strip("*_` ")
        no_undo = bool(re.search(r"\((?:can'?t|cannot|can not)\s+undo\)", clean, re.I))
        clean = re.sub(r"\s*\((?:can'?t|cannot|can not)\s+undo\)\s*", " ", clean, flags=re.I).strip()
        clean = re.sub(r"\s+([.,;:!?])", r"\1", clean)
        if clean:
            # The agent's own judgment: None (unknown) unless it marked the step.
            steps.append({"text": clean[:200], "tool": "agent", "undoable": False if no_undo else None})
    return steps


def who_works(tier: str, settings: DojiSettings, *, on_screen: bool = False) -> tuple[str, str]:
    """The agent the user chose for this kind of work, and its model ("" = its default)."""
    if on_screen and settings.screenAgent:
        return settings.screenAgent, settings.screenModel
    if tier != "task" and settings.quickAgent:
        return settings.quickAgent, settings.quickModel
    return settings.codingAgent, (settings.quickModel if tier != "task" else "") or settings.codingAgentModel


def tier_profile(tier: str, settings: DojiSettings, *, on_screen: bool = False) -> TierProfile:
    raw_timeout = int(settings.timeoutSeconds)
    # 0 disables the timeout; positive values use the user's timeoutSeconds across every tier (no 90s cap).
    main_timeout = 0 if raw_timeout <= 0 else max(15, raw_timeout)
    raw_inactivity = int(getattr(settings, "inactivityTimeoutSeconds", 0) or 0)
    inactivity_timeout = 0 if raw_inactivity <= 0 else max(1, raw_inactivity)
    agent, model = who_works(tier, settings, on_screen=on_screen)
    if tier in ("answer", "quick"):
        return TierProfile(tier, main_timeout, False, model, "low", inactivity_timeout, agent)
    # Only multi-step tasks continue the shared session, so one-off commands do not pile up context.
    return TierProfile("task", main_timeout, bool(settings.persistSession), model, "", inactivity_timeout, agent)


def _pretty_tool_label(tool_name: str, step_index: int) -> str:
    clean = tool_name.split("__")[-1]
    labels = {
        "observe_desktop": "Reading screen...",
        "get_window_state": "Inspecting window...",
        "list_apps": "Checking apps...",
        "list_windows": "Checking windows...",
        "open_app": "Opening app...",
        "highlight_window": "Showing window...",
        "point_at": "Showing you...",
        "your_turn": "Your turn",
        "fetch_window": "Fetching window...",
        "click": "Clicking...",
        "move_mouse": "Moving mouse...",
        "pointer_drag": "Dragging...",
        "mouse_down": "Holding mouse...",
        "mouse_up": "Releasing mouse...",
        "wait": "Waiting...",
        "ask_user": "Asking you...",
        "type_text": "Typing...",
        "press_key": "Pressing key...",
        "scroll": "Scrolling...",
        "drag": "Moving window...",
        "resize": "Resizing window...",
        "set_window_frame": "Arranging window...",
        "music_control": "Controlling music...",
        "open_url": "Opening site...",
        "search_web": "Searching web...",
        "search_site": "Searching site...",
        "Read": "Reading file...",
        "Edit": "Editing file...",
        "Write": "Writing file...",
        "Bash": "Running command...",
        "Glob": "Scanning workspace...",
        "Grep": "Searching files...",
    }
    action = labels.get(clean, f"Using {clean}...")
    return f"Step {max(1, step_index)}: {action}"


def extract_session_id(event: dict[str, Any]) -> str | None:
    """Pull a resumable session/conversation/thread ID out of any supported CLI stream event."""
    for key in ("session_id", "sessionID", "conversation_id", "thread_id"):
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    result = event.get("result")
    if isinstance(result, dict):
        value = result.get("conversation_id") or result.get("session_id")
        if isinstance(value, str) and value:
            return value
    return None


class CodingAgentPlanner:
    """Drives Doji via the user's installed coding agent CLI (no separate API key required), with optional API fallback."""

    def __init__(
        self,
        desktop: DesktopService,
        base_url_provider: Callable[[], str | None],
        prompts: PromptLibrary | None = None,
        usage_ledger: UsageLedger | None = None,
        fast_engine: FastEngine | None = None,
        files: FileKeeper | None = None,
        watch_context_provider: Callable[[], str] | None = None,
    ) -> None:
        self._desktop = desktop
        # Copies of files around each job, for undo. None (as in tests) keeps none.
        self.files = files
        self.watch_context_provider = watch_context_provider
        # Reading a plan starts the agent's own program, so only the real daemon does it without being asked.
        self.reads_plans = False
        # None (as in tests) means every request goes to the coding agent.
        self.fast = fast_engine
        self._base_url_provider = base_url_provider
        self._prompts = prompts or PromptLibrary()
        self._lock = threading.RLock()
        # Active runs keyed by cursor/run id; several runs may be in flight at once.
        self._runs: dict[str, _RunState] = {}
        # Each HTTP request runs on its own thread; this holds that thread's run id so the
        # CLI launchers (which only know the shared cursor id) register under the right run.
        self._local = threading.local()
        self._session_ids: dict[str, str] = {}
        self._last_task_at = 0.0
        self._last_quick_at = 0.0
        # Who did the last request: ("fast", "") or an agent and its model. A "yes" goes back to them.
        self._last_worker = ("", "")
        self._last_kind = ("", False)   # its tier, and whether it was on the screen
        self._moved_from = ""   # the agent the user chose for it, when Doji took another plan
        # Agents that said their plan is used up, and until when Doji believes it.
        self._used_up: dict[str, float] = {}
        self._warm_agy: _WarmAgyWorker | None = None
        self.usage_ledger = usage_ledger or UsageLedger()
        self._plans_read_at = -PLANS_FRESH_SECONDS

    @property
    def prompts(self) -> PromptLibrary:
        return self._prompts

    def system_prompt(self, tier: str, settings: DojiSettings, *, has_mcp: bool = True) -> str:
        return self._prompts.compose_system_prompt(
            tier,
            safety_mode=settings.safetyMode,
            interaction_mode=settings.interactionMode,
            workspace_dir=settings.workspaceDir,
            base_url=self._base_url_provider() or "",
            has_mcp=has_mcp,
        )

    def fast_instructions(self, settings: DojiSettings) -> str:
        """What the fast engine knows: its own short rules, the safety rules and the user's facts."""
        facts = self._prompts.read_memory() or "(nothing saved yet)"
        parts = [self._prompts.load("FAST.md"), self._prompts.safety_for(settings.safetyMode), f"## About the user\n\n{facts}"]
        return "\n\n".join(p.strip() for p in parts if p and p.strip()) + "\n"

    def uses_fast(self, prompt: str, tier: str, settings: DojiSettings, *, about_screen: bool = False) -> bool:
        """True when this request goes to the fast engine instead of the coding agent."""
        if self.fast is None or settings.screenEngine != "fast" or settings.backend != "coding_agent":
            return False
        return wants_screen(prompt, tier, about_screen=about_screen) and self.fast.available()

    def _who_asked(self, prompt: str) -> tuple[str, str]:
        """For a short answer like "yes": who did the request before it. They know what it is about."""
        if not is_bare_reply(prompt):
            return "", ""
        with self._lock:
            recent = time.time() - max(self._last_task_at, self._last_quick_at) < FOLLOW_UP_WINDOW_SECONDS
            return self._last_worker if recent else ("", "")

    def warm(self, settings: DojiSettings) -> bool:
        """Get the fast engine (or warm agy worker) ready while the user is still typing, and see how full the plans are."""
        if self.reads_plans and settings.planChoice != "mine" and settings.backend == "coding_agent":
            threading.Thread(target=self.refresh_plan_limits, args=(settings,), name="doji-plans", daemon=True).start()
        if settings.backend != "coding_agent":
            return False
        if self.fast is not None and settings.screenEngine == "fast":
            return self.fast.warm(self.fast_instructions(settings), settings.fastModel)
        if settings.warmWorker and self._uses_agy(settings):
            return self._prewarm_agy(settings)
        return False

    @staticmethod
    def _uses_agy(settings: DojiSettings) -> bool:
        """True when agy is selected for quick, screen, or coding work."""
        return "agy" in (
            (settings.codingAgent or "").strip().lower(),
            (settings.quickAgent or "").strip().lower(),
            (settings.screenAgent or "").strip().lower(),
        )

    def _agy_warm_spec(
        self,
        binary: str,
        settings: DojiSettings,
        profile: TierProfile,
        cid: str = "doji",
    ) -> tuple[tuple[str, ...], list[str], str, dict[str, str]]:
        workdir = settings.workspaceDir if Path(settings.workspaceDir).is_dir() else str(Path.home())
        base_url = self._base_url_provider() or ""
        env = agent_environment(bool(self._desktop.privacy.app()))
        env["DOJI_BASE_URL"] = base_url
        env["DOJI_CURSOR_ID"] = cid
        cmd = [
            binary,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--mode",
            "auto",
            "--disable-slash-commands",
        ]
        if settings.safetyMode != "confirm_destructive":
            cmd.append("--dangerously-skip-permissions")
        if profile.model:
            cmd.extend(["--model", profile.model])
        if profile.agy_effort:
            cmd.extend(["--effort", profile.agy_effort])
        key = (binary, workdir, settings.safetyMode, settings.interactionMode, profile.model, profile.agy_effort, base_url, self._desktop.privacy.app())
        return key, cmd, workdir, env

    def _prewarm_agy(self, settings: DojiSettings) -> bool:
        """Boot the persistent stream-json agy worker in the background while the user is typing."""
        binary = shutil.which("agy")
        if not binary:
            return False
        on_screen = settings.screenEngine == "agent" and (settings.screenAgent or settings.codingAgent) == "agy"
        profile = tier_profile("quick", settings, on_screen=on_screen)
        if profile.agent != "agy":
            profile = tier_profile("task", settings)
        if profile.agent != "agy":
            return False
        key, cmd, workdir, env = self._agy_warm_spec(binary, settings, profile)
        try:
            worker, _ = self._acquire_warm_agy(key=key, cmd=cmd, workdir=workdir, env=env)
        except OSError:
            return False
        if worker is None:
            return False
        with self._lock:
            worker.last_used_at = time.time()
            worker.in_use = False
        return True

    @property
    def _gate(self) -> RunGate | None:
        gate = getattr(self._desktop, "gate", None)
        return gate if isinstance(gate, RunGate) else None

    def reset_sessions(self) -> None:
        if self.fast is not None:
            self.fast.new_conversation()
        with self._lock:
            self._session_ids.clear()
            self._last_task_at = 0.0
            self._last_quick_at = 0.0
            self._last_worker = ("", "")
        self._close_warm_agy()

    def _close_warm_agy(self, target: _WarmAgyWorker | None = None) -> None:
        with self._lock:
            worker = self._warm_agy
            if worker is None or (target is not None and worker is not target):
                return
            self._warm_agy = None
        for stream in (worker.proc.stdin, worker.proc.stdout, worker.proc.stderr):
            try:
                if stream and not stream.closed:
                    stream.close()
            except Exception:
                pass
        self._kill(worker.proc)
        try:
            worker.proc.wait(timeout=1.0)
        except Exception:
            pass

    @staticmethod
    def _drain_stderr(proc: subprocess.Popen, tail: list[str]) -> None:
        try:
            if proc.stderr is None:
                return
            for line in proc.stderr:
                text = line.strip()
                if text:
                    tail.append(text)
                    if len(tail) > 20:
                        del tail[:-20]
        except Exception:
            pass

    def _acquire_warm_agy(
        self,
        *,
        key: tuple[str, ...],
        cmd: list[str],
        workdir: str,
        env: dict[str, str],
    ) -> tuple[_WarmAgyWorker | None, bool]:
        """Return (worker, is_warm_hit). Returns (None, False) if the warm worker is busy."""
        retired: _WarmAgyWorker | None = None
        now = time.time()
        with self._lock:
            existing = self._warm_agy
            if existing is not None:
                if existing.in_use:
                    return None, False
                alive = existing.proc.poll() is None
                fresh = (
                    alive
                    and existing.key == key
                    and existing.turns < WARM_WORKER_MAX_TURNS
                    and (now - existing.last_used_at) < WARM_WORKER_IDLE_SECONDS
                )
                if fresh:
                    existing.in_use = True
                    return existing, True
                retired = existing
                self._warm_agy = None

        if retired is not None:
            try:
                if retired.proc.stdin and not retired.proc.stdin.closed:
                    retired.proc.stdin.close()
            except Exception:
                pass
            self._kill(retired.proc)

        proc = subprocess.Popen(
            cmd,
            cwd=workdir,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        tail: list[str] = []
        threading.Thread(target=self._drain_stderr, args=(proc, tail), daemon=True).start()
        worker = _WarmAgyWorker(key=key, proc=proc, turns=0, last_used_at=now, in_use=True, stderr_tail=tail)
        with self._lock:
            if self._warm_agy is None:
                self._warm_agy = worker
        return worker, False

    def effective_tier(self, prompt: str) -> str:
        """classify_tier, except a short reply right after a task/quick run keeps context."""
        tier = classify_tier(prompt)
        if tier != "task" and is_follow_up_reply(prompt):
            now = time.time()
            with self._lock:
                recent_task = now - self._last_task_at < FOLLOW_UP_WINDOW_SECONDS
                recent_quick = now - self._last_quick_at < FOLLOW_UP_WINDOW_SECONDS
            if recent_task:
                return "task"
            if tier == "answer" and recent_quick:
                return "quick"
        return tier

    def session_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            live: list[str] = []
            active_runs: list[dict[str, Any]] = []
            for rid, st in self._runs.items():
                if st.proc is None or st.proc.poll() is None:
                    live.append(rid)
                    active_runs.append(
                        {
                            "runId": rid,
                            "prompt": st.prompt[:200],
                            "tier": st.tier,
                            "elapsedSeconds": round(max(0.0, now - st.started_at), 1) if st.started_at else 0.0,
                            "idleSeconds": round(max(0.0, now - st.last_activity_at), 1) if st.last_activity_at else 0.0,
                        }
                    )
            return {
                "sessions": dict(self._session_ids),
                "activeRun": bool(live),
                "activeRunIds": live,
                "activeRuns": active_runs,
            }

    # ---- per-run state -------------------------------------------------

    def _begin_run_state(self, run_id: str, prompt: str = "", tier: str = "") -> None:
        now = time.monotonic()
        with self._lock:
            self._runs[run_id] = _RunState(started_at=now, last_activity_at=now, prompt=prompt, tier=tier)

    def _touch_activity(self, run_id: str) -> None:
        with self._lock:
            state = self._runs.get(run_id)
            if state is not None:
                state.last_activity_at = time.monotonic()

    def _start_inactivity_watchdog(self, run_id: str, inactivity_timeout: int) -> threading.Event | None:
        if inactivity_timeout <= 0:
            return None
        stop_event = threading.Event()
        poll_interval = min(5.0, max(0.05, float(inactivity_timeout) / 4.0))

        def _watch() -> None:
            while not stop_event.wait(poll_interval):
                with self._lock:
                    state = self._runs.get(run_id)
                    if state is None or state.cancelled or state.timed_out:
                        return
                    if self._gate is not None and self._gate.waiting_for_user:
                        state.last_activity_at = time.monotonic()  # the user paused it; it isn't stuck
                    idle = time.monotonic() - state.last_activity_at
                if idle >= float(inactivity_timeout):
                    self._on_timeout(run_id, reason="inactivity")
                    return

        threading.Thread(target=_watch, daemon=True).start()
        return stop_event

    def _end_run_state(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(run_id, None)

    def _attach_proc(self, run_id: str, proc: subprocess.Popen) -> None:
        with self._lock:
            state = self._runs.setdefault(run_id, _RunState())
            state.proc = proc
            already_cancelled = state.cancelled
        if already_cancelled:
            # Stop was pressed while the context was still being gathered.
            self._kill(proc)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

    def cancel_active(self, run_id: str | None = None) -> bool:
        """Stop one run (run_id) or every active run. Returns True if anything was stopped."""
        with self._lock:
            if run_id:
                targets = [self._runs[run_id]] if run_id in self._runs else []
            else:
                targets = list(self._runs.values())
            for state in targets:
                state.cancelled = True
            procs = [st.proc for st in targets if st.proc is not None]
        for proc in procs:
            self._kill(proc)
        return bool(targets)

    def _on_timeout(self, run_id: str, reason: str = "wall_clock") -> None:
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return
            if reason == "wall_clock" and self._gate is not None and (self._gate.waiting_for_user or self._gate.sharing):
                later = threading.Timer(PAUSED_EXTRA_SECONDS, self._on_timeout, args=(run_id,))
                later.daemon = True
                later.start()
                return
            state.timed_out = True
            state.timeout_reason = reason
        self.cancel_active(run_id)

    def _was_timed_out(self, run_id: str) -> bool:
        with self._lock:
            state = self._runs.get(run_id)
            return bool(state and state.timed_out)

    def _timeout_reason(self, run_id: str) -> str:
        with self._lock:
            state = self._runs.get(run_id)
            return state.timeout_reason if state else ""

    def _was_cancelled(self, run_id: str) -> bool:
        with self._lock:
            state = self._runs.get(run_id)
            return bool(state and state.cancelled)

    def build_context_prompt(
        self,
        prompt: str,
        selected_window: str | None,
        settings: DojiSettings,
        include_http_hint: bool = False,
        tier: str | None = None,
    ) -> tuple[str, str | None]:
        """The user-turn text: the request plus only as much desktop context as the tier needs.

        answer -> no desktop snapshot at all (the agent can still call tools if needed)
        quick  -> apps + windows; screenshot + AT-SPI only when the request is visual
        task   -> full snapshot of the target window
        """
        tier = tier or classify_tier(prompt)
        shot_path = None
        snapshot_block = ""
        screen = getattr(self._local, "screen_context", None)

        # With a captured screen, only a multi-step task needs a fresh snapshot on top of it.
        if tier != "answer" and (not screen or tier == "task"):
            t_obs0 = time.perf_counter()
            visual = tier == "task" or needs_visual_context(prompt)
            obs = self._desktop.observe_desktop(
                selected_window=selected_window,
                max_nodes=220,
                image_mode="path" if visual else "omit",
                include_window_state=visual,
            )
            timings = getattr(self._local, "timings", None)
            if isinstance(timings, dict):
                timings["observeMs"] = round((time.perf_counter() - t_obs0) * 1000.0, 1)
            if obs.get("observedWindow") and obs["observedWindow"].get("screenshot"):
                shot_path = obs["observedWindow"]["screenshot"].get("imagePath")

            compact_obs: dict[str, Any] = {
                "frontmostApp": obs.get("frontmostApp"),
                "runningApps": [
                    {"name": a["name"], "bundleID": a["bundleID"], "onscreenWindowCount": a["onscreenWindowCount"]}
                    for a in (obs.get("runningApps") or [])[:12]
                ],
                "frontmostWindows": [
                    {"windowID": w["windowID"], "title": w["title"], "bundleID": w["bundleID"], "frame": w["frameAppKit"], "isFocused": w["isFocused"]}
                    for w in (obs.get("frontmostWindows") or [])[:8]
                ],
                "mouse": obs.get("currentMouseAppKit"),
                "selectedWindowHint": selected_window,
            }
            if shot_path:
                shot = obs["observedWindow"]["screenshot"] or {}
                compact_obs["screenshotPath"] = shot_path
                compact_obs["screenshotPixelSize"] = [shot.get("pixelWidth"), shot.get("pixelHeight")]
                compact_obs["atspiPreview"] = (
                    ((obs.get("observedWindow") or {}).get("tree") or {}).get("renderedTextPreview", "")[:900]
                )
            snapshot_block = f"Desktop snapshot (taken just now):\n{json.dumps(compact_obs, ensure_ascii=False)}\n"

        # TOOLS.md already documents the HTTP fallback for every tier except 'answer'.
        base_url = self._base_url_provider()
        text_only = bool(getattr(self._local, "text_only", False))
        http_block = ""
        if include_http_hint and base_url and tier == "answer" and not text_only:
            http_block = (
                f"If you need a desktop action and Doji's MCP tools are not loaded, POST JSON to "
                f"{base_url}/v1/<action> (for example {base_url}/v1/open_app) with curl -K \"${{TMPDIR:-/tmp}}/doji/curl-auth\".\n"
            )

        screen_block = ""
        if screen:
            screen_block = screen_context_prompt_block(screen)
            # Attach the captured screenshot (codex -i, opencode --file) instead of a fresh one,
            # which would show Doji's own card rather than what the user asked about.
            if screen.get("screenshotPath") and Path(str(screen["screenshotPath"])).exists():
                shot_path = str(screen["screenshotPath"])

        watch_block = ""
        if callable(self.watch_context_provider) and not text_only:
            try:
                watch_block = str(self.watch_context_provider() or "")
            except Exception:
                watch_block = ""

        full_prompt = (
            f"User request: {prompt}\n"
            f"Workspace directory: {settings.workspaceDir}\n"
            f"{self._desktop.privacy.told()}"
            f"{http_block}"
            f"{watch_block}"
            f"{screen_block}"
            f"{snapshot_block}"
            f"{self._guide_text('point_at')}"
            f"{self._game_text()}"
        )
        return full_prompt, shot_path

    def _guiding(self) -> bool:
        return bool(getattr(self._local, "guide", False))

    def _read_only(self) -> bool:
        """A coding agent must not change anything: it plans, or only shows the user where things are."""
        return self._plan_only() or self._guiding()

    def _guide_text(self, tool: str) -> str:
        """What the model hears with a request that asks how or where; `tool` is what pointing is called there."""
        return f"\n{self._prompts.load('GUIDE.md').replace('{{point}}', tool)}" if self._guiding() else ""

    def _game_text(self) -> str:
        """What the model hears with a request to play against the user."""
        return f"\n{self._prompts.load('GAME.md')}" if getattr(self._local, "game", False) else ""

    def _plan_only(self) -> bool:
        return bool(getattr(self._local, "plan_only", False))

    def plan(
        self,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None = None,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Ask the coding agent for its plan without acting.

        Every CLI runs in its read-only/plan mode (claude --permission-mode plan, codex read-only
        sandbox, agy --mode plan, opencode --agent plan), the session is not resumed or saved, and
        the caller blocks Doji's desktop actions for the duration (see ActionLog.blocking).
        """
        plan_settings = DojiSettings(**settings.__dict__)
        plan_settings.persistSession = False
        self._local.plan_only = True
        self._local.tier_override = "task"
        self._local.planned_task = prompt
        try:
            result = self._run(PLAN_ONLY_PROMPT.format(task=prompt), plan_settings, selected_window, cursor, None)
        finally:
            self._local.plan_only = False
            self._local.tier_override = None
            self._local.planned_task = None
        text = str(result.get("summary") or "")
        steps = parse_plan_steps(text) if result.get("ok") else []
        return {
            "ok": bool(result.get("ok")) and bool(steps),
            "summary": text if result.get("ok") else str(result.get("summary") or "The agent couldn't plan this."),
            "steps": steps,
            "tier": result.get("tier") or "task",
            "warnings": list(result.get("warnings") or []),
        }

    def run(
        self,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None = None,
        cursor: dict[str, Any] | None = None,
        on_delta: Callable[[str], None] | None = None,
        screen_context: dict[str, Any] | None = None,
        *,
        tier_override: str | None = None,
        text_only: bool = False,
    ) -> dict[str, Any]:
        # build_context_prompt reads this, so every agent backend gets the captured screen.
        prev_tier = getattr(self._local, "tier_override", None)
        prev_text_only = getattr(self._local, "text_only", False)
        self._local.screen_context = screen_context
        self._local.instead = None
        if tier_override is not None:
            self._local.tier_override = tier_override
        self._local.text_only = bool(text_only)
        try:
            with self._desktop.privacy.for_model():
                result = self._run(prompt, settings, selected_window, cursor, on_delta)
                # Its plan is used up, or a short job turned out to be a big one: someone else goes on, once.
                if (instead := result.pop("instead", None)) is not None:
                    self._local.instead = instead
                    result = self._run(prompt, settings, selected_window, cursor, on_delta)
                    result.pop("instead", None)
                return result
        finally:
            self._local.screen_context = self._local.instead = None
            if tier_override is not None:
                self._local.tier_override = prev_tier
            self._local.text_only = prev_text_only

    def _run(
        self,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cursor: dict[str, Any] | None,
        on_delta: Callable[[str], None] | None,
    ) -> dict[str, Any]:
        instead: _Instead | None = getattr(self._local, "instead", None)
        tier = getattr(self._local, "tier_override", None) or (instead.tier if instead is not None else "") or self.effective_tier(prompt)
        if settings.backend == "api":
            result = self._run_openai_compatible_api(prompt, settings, selected_window, cursor, on_delta)
            result["tier"] = tier
            return result

        # Offline fast-path: if the machine has no default network route, avoid a 90s cloud CLI timeout.
        if not has_default_network_route():
            local_target = discover_local_api_target(settings)
            if local_target is not None:
                local_settings = DojiSettings(**settings.__dict__)
                local_settings.apiBaseURL, local_settings.apiModel = local_target
                result = self._run_openai_compatible_api(prompt, local_settings, selected_window, cursor, on_delta)
                result["tier"] = "offline_local"
                result["warnings"] = [
                    f"Offline mode: ran locally via {local_target[1]}.",
                    *(result.get("warnings") or []),
                ]
                return result
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "offline",
                "summary": "You are offline and no local model (Ollama) is running. Built-in and learned desktop commands still work offline.",
                "steps": [],
                "warnings": ["Start Ollama locally for offline AI answers, or reconnect to use your cloud coding agent."],
                "suggestedActions": [],
                "tier": tier,
            }

        # A plan is made by whoever would do the work, so judge the task, not the planning prompt.
        task = getattr(self._local, "planned_task", None) or prompt
        text_only = bool(getattr(self._local, "text_only", False))
        shown = False if text_only else asks_to_be_shown(task)
        game = False if text_only else (asks_to_play(task) and not self._plan_only())
        about_screen = False if text_only else (shown or game or getattr(self._local, "screen_context", None) is not None)
        use_fast = False if text_only else self.uses_fast(task, tier, settings, about_screen=about_screen)
        on_screen = False if text_only else wants_screen(task, tier, about_screen=about_screen)
        profile = tier_profile(tier, settings, on_screen=settings.screenEngine == "agent" and on_screen)
        asked_by, its_model = ("", "") if text_only else self._who_asked(task)
        if asked_by and asked_by != "fast":
            use_fast, profile = False, replace(profile, agent=asked_by, model=its_model)
        note = moved_from = ""
        chosen = "codex" if use_fast else profile.agent
        if instead is not None:
            use_fast, note = instead.fast, instead.why
            profile = replace(profile, agent=instead.agent, model=instead.model)
            prompt += instead.told
            moved_from = instead.moved_from
        elif not asked_by and (move := self._another_plan(chosen, tier, on_screen, settings)):
            note, moved_from = move.why, chosen
            use_fast = move.agent == "codex" and on_screen and self.fast is not None and self.fast.available()
            if not use_fast:
                profile = replace(profile, agent=move.agent, model=plan_router.model_for(move.agent, tier, settings))
        # Who asks how or where wants to do it themselves, so Doji shows it and can't do anything (run_gate.py).
        self._local.guide = guide = shown and not self._plan_only()
        self._local.game = game  # they take turns, so the user's mouse doesn't pause Doji
        agent_id = profile.agent
        binary = shutil.which(agent_id)
        if not binary:
            # Another installed agent does it: the one for bigger jobs if that is there. It doesn't have the other one's models.
            detected = sorted((a for a in detect_coding_agents() if a["available"]), key=lambda a: a["id"] != settings.codingAgent)
            if detected:
                agent_id = str(detected[0]["id"])
                binary = str(detected[0]["path"])
                profile = replace(profile, agent=agent_id, model=settings.codingAgentModel if agent_id == settings.codingAgent else "")
                note = ""
            else:
                return {
                    "contractVersion": CONTRACT_VERSION,
                    "ok": False,
                    "status": "unavailable",
                    "summary": NO_AGENT,
                    "steps": [],
                    "warnings": [],
                    "suggestedActions": [],
                }

        session = self._desktop.cursor.begin_run(cursor)
        cid = session["id"]
        steps: list[dict[str, Any]] = []
        warnings: list[str] = []
        # The cursor id is shared by every run from the panel, so runs get their own id: the same
        # one the gate uses, so that stopping a run by its id reaches both.
        gate_run = None if text_only else (self._gate.current() if self._gate is not None else None)
        if gate_run is not None:
            gate_run.can_look = True
            gate_run.guide, gate_run.sharing = guide, game
        run_id = gate_run.id if gate_run is not None else uuid.uuid4().hex[:12]
        t_run0 = time.perf_counter()
        timings: dict[str, float] = {}
        self._local.run_id = run_id
        self._local.timings = timings
        usage = UsageAccumulator(agent_id)
        self._local.usage = usage
        plan_probe: dict[str, Any] | None = None
        agent_ran = False
        # A short job on a small model may ask for a bigger one, as long as it is the first to try.
        bigger = tier_profile("task", settings)
        if note:
            bigger = replace(bigger, agent=profile.agent, model=plan_router.model_for(profile.agent, "task", settings))
        may_ask = instead is None and tier == "quick" and not on_screen and not self._read_only() and (profile.agent, profile.model) != (bigger.agent, bigger.model)
        files = None if text_only else self._keep_files(task, tier, on_screen, use_fast, agent_id, settings)
        self._begin_run_state(run_id, prompt=prompt, tier=tier)

        try:
            summary: str | None = None
            agent_prompt = prompt
            if use_fast:
                try:
                    summary = self._run_fast(prompt, settings, selected_window, cid, steps, on_delta, profile)
                except HandOff as handoff:
                    if handoff.steps_done:
                        done = "; ".join(str(s["summary"]) for s in steps if s.get("ok"))[:600]
                        agent_prompt = f"{prompt}\n\nDoji already did this on screen for the request: {done}. Continue from there."
                except EngineUnavailable as exc:
                    if not self._was_cancelled(run_id):
                        warnings.append(f"The fast engine wasn't available ({exc}), so {AGENT_NAMES[agent_id]} did this.")
            if summary is None and not self._was_cancelled(run_id):
                agent_ran = True
                plan_probe = self._start_plan_probe(agent_id, binary)
                if may_ask:
                    agent_prompt += ASK_FOR_MORE
                summary = self._run_agent(agent_id, binary, agent_prompt, settings, selected_window, cid, steps, warnings, on_delta, profile)
            engine = agent_id if agent_ran else "fast"

            timings["totalMs"] = round((time.perf_counter() - t_run0) * 1000.0, 1)

            if self._was_timed_out(run_id):
                reason = self._timeout_reason(run_id)
                if reason == "inactivity":
                    note = f"Doji stopped, because {AGENT_NAMES[agent_id]} was silent for {_duration(profile.inactivity_timeout)}."
                else:
                    note = f"Doji stopped after {_duration(profile.timeout)}, your limit for a run."
                note += " You can change that in the settings."
                self._desktop.cursor.failure(cid, note)
                self._desktop.cursor.finish_run(cid, ok=False, summary=note)
                return {
                    "contractVersion": CONTRACT_VERSION,
                    "ok": False,
                    "status": "failed",
                    "summary": note,
                    "steps": steps,
                    "warnings": warnings,
                    "suggestedActions": [],
                    "tier": tier,
                    "runId": run_id,
                    "timings": dict(timings),
                }

            if self._was_cancelled(run_id):
                return self._stopped_result(cid, run_id, tier, steps, warnings, timings)

            if may_ask and agent_ran and (summary or "").strip().strip("*`.").endswith(NEEDS_MORE):
                name = AGENT_NAMES.get(bigger.agent, bigger.agent)
                why = f"{name} did this with the model for bigger jobs, because the one for short jobs passed it on."
                if shutil.which(bigger.agent):
                    return {"instead": _Instead(bigger.agent, bigger.model, False, why, _done_so_far(steps), "task")}
                summary = "This is too big for the model you chose for short jobs. Pick another one in the settings."

            self._desktop.cursor.finish_run(cid, ok=True, summary="" if text_only else summary)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                **({"note": note} if note and engine == ("fast" if use_fast else agent_id) else {}),
                "status": "completed",
                "summary": summary or "Completed.",
                "steps": steps,
                "warnings": warnings,
                "suggestedActions": [],
                "tier": tier,
                "engine": engine,
                # Nothing to learn from it: the next time the user's part is different.
                **({"withUser": True} if guide or (gate_run is not None and gate_run.sharing) else {}),
                "runId": run_id,
                "timings": dict(timings),
            }
        except Exception as exc:
            timings["totalMs"] = round((time.perf_counter() - t_run0) * 1000.0, 1)
            if self._was_cancelled(run_id) and not self._was_timed_out(run_id):
                return self._stopped_result(cid, run_id, tier, steps, warnings, timings)
            msg = str(exc)
            # If the cloud CLI failed due to a network error, try a local Ollama/OpenAI-compatible server automatically.
            if _looks_like_network_error(msg):
                local_target = discover_local_api_target(settings)
                if local_target is not None:
                    local_settings = DojiSettings(**settings.__dict__)
                    local_settings.apiBaseURL, local_settings.apiModel = local_target
                    local_res = self._run_openai_compatible_api(prompt, local_settings, selected_window, cursor, on_delta)
                    local_res["tier"] = "offline_local"
                    local_res["warnings"] = [
                        f"Cloud agent unreachable; fell back to local model {local_target[1]}.",
                        *(local_res.get("warnings") or []),
                    ]
                    return local_res
            if plan_router.used_up(msg):
                with self._lock:
                    self._used_up["codex" if use_fast and not agent_ran else agent_id] = time.time() + USED_UP_SECONDS
                if instead is None and (step_in := self._step_in("codex" if use_fast and not agent_ran else agent_id, tier, on_screen, settings, steps)):
                    return {"instead": step_in}
            why = _why_it_failed(agent_id, msg)
            self._desktop.cursor.failure(cid, why)
            self._desktop.cursor.finish_run(cid, ok=False, summary=why)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "failed",
                "summary": why,
                "steps": steps,
                "warnings": warnings + [msg],
                "suggestedActions": [],
                "tier": tier,
                "runId": run_id,
                "timings": dict(timings),
            }
        finally:
            self._end_run_state(run_id)
            self._local.run_id = None
            self._local.timings = None
            self._local.usage = None
            self._local.guide = self._local.game = False
            self._files_done(files, task)
            if agent_ran or not use_fast:
                try:
                    # Claude's plan share comes from `/usage` before and after in _finish_plan_probe,
                    # never mixed with streamed rate_limit_event values (different rounding).
                    self.usage_ledger.record(agent_id, usage, include_plan=not (plan_probe and agent_id == "claude"))
                except OSError as exc:
                    warnings.append(f"Could not save token usage: {exc}")
                self._finish_plan_probe(plan_probe, usage, profile.model)
            now = time.time()
            with self._lock:
                self._last_worker = (agent_id, profile.model) if agent_ran or not use_fast else ("fast", "")
                self._last_kind = (tier, on_screen)
                self._moved_from = moved_from
                if tier == "task":
                    self._last_task_at = now
                elif tier == "quick":
                    self._last_quick_at = now

    # ---- which plan ------------------------------------------------------

    def _plans(self, on_screen: bool, settings: DojiSettings) -> list[str]:
        """The agents on this computer that could do this, without those whose plan is used up."""
        now = time.time()
        with self._lock:
            empty = {agent for agent, until in self._used_up.items() if until > now}
        limits = self.usage_ledger.summary()["limits"]
        here = [
            agent for a in detect_coding_agents() if a["available"] and (agent := str(a["id"])) not in empty
            and ((left := plan_router.room(limits.get(agent))) is None or left > plan_router.STAY_UNTIL)
        ]
        if on_screen:   # only these have been tried on the screen, next to what the user chose themselves
            here = [a for a in here if a in ("claude", "codex", settings.screenAgent)]
        return here

    def _another_plan(self, chosen: str, tier: str, on_screen: bool, settings: DojiSettings) -> plan_router.Move | None:
        if settings.planChoice == "mine" or self._plan_only():
            return None
        others = self._plans(on_screen, settings)
        now = time.time()
        with self._lock:
            worker, kind, moved_from = self._last_worker[0], self._last_kind, self._moved_from
            talking = now - max(self._last_task_at, self._last_quick_at) < FOLLOW_UP_WINDOW_SECONDS and kind == (tier, on_screen)
            out = self._used_up.get(chosen, 0) > now
        limits = self.usage_ledger.summary()["limits"]
        worker = "codex" if worker == "fast" else worker
        if out and (best := max((a for a in others if a != chosen), key=lambda a: plan_router.room(limits.get(a)) or 0.0, default="")):
            return plan_router.Move(best, _USED_UP_NOTE.format(best=AGENT_NAMES.get(best, best), chosen=AGENT_NAMES.get(chosen, chosen)))
        if talking and moved_from == chosen and worker != chosen and worker in others:
            # It knows what the last request was about, so it goes on unless its plan runs out.
            if plan_router.choose(worker, others, limits, settings.planChoice, talking=True) is None:
                return plan_router.Move(worker, "")
        return plan_router.choose(chosen, others, limits, settings.planChoice, talking=talking and worker == chosen)

    def _step_in(self, out: str, tier: str, on_screen: bool, settings: DojiSettings, steps: list[dict[str, Any]]) -> _Instead | None:
        """Who goes on with a job when the plan of `out` is used up."""
        if settings.planChoice == "mine" or self._plan_only():
            return None
        limits = self.usage_ledger.summary()["limits"]
        others = [a for a in self._plans(on_screen, settings) if a != out and agent_signed_in(a) is not False]
        if not others:
            return None
        # One with a known reading goes first; without any, an installed agent is still worth a try.
        best = max(others, key=lambda a: (left if (left := plan_router.room(limits.get(a))) is not None else 0.01, a == settings.codingAgent))
        fast = best == "codex" and on_screen and self.fast is not None and self.fast.available()
        why = _USED_UP_NOTE.format(best=AGENT_NAMES.get(best, best), chosen=AGENT_NAMES.get(out, out))
        return _Instead(best, plan_router.model_for(best, tier, settings), fast, why, _done_so_far(steps), moved_from=out)

    # ---- undo for files ---------------------------------------------------

    def _keep_files(self, task: str, tier: str, on_screen: bool, use_fast: bool, agent: str, settings: DojiSettings) -> FileJob | None:
        """Copy what this job may change. A job on the screen only counts when it is about files."""
        self._local.files = None
        if self.files is None or not settings.keepFiles or self._read_only() or getattr(self._local, "game", False):
            return None
        around = tier != "answer" and (not on_screen or bool(ABOUT_FILES.search(task)))
        if not around and (use_fast or agent != "claude"):   # only Claude says before each step what it is about to change
            return None
        # A kept-warm agy can act at once. The others take a few seconds to start, and Claude's steps wait for the copies.
        job = self.files.begin(task, settings.workspaceDir, look_around=around, meanwhile=not use_fast and agent != "agy")
        self._local.files = job
        return job

    def _files_done(self, job: FileJob | None, task: str) -> None:
        self._local.files = None
        record = job.finish(task) if job is not None else None
        log = getattr(self._desktop, "_action_log", None)
        if record is None or log is None or self.files is None:
            return
        name, keeper = str(record["id"]), self.files
        undo = (lambda: keeper.put_back(name)) if record["back"] else None
        log.record("files", record["description"], undo=undo, undo_label=FILES_BACK, reason="There was no room for copies of these files.")

    def _stopped_result(
        self, cid: str, run_id: str, tier: str, steps: list[dict[str, Any]], warnings: list[str], timings: dict[str, float]
    ) -> dict[str, Any]:
        self._desktop.cursor.finish_run(cid, ok=False, summary="Stopped.")
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": False,
            "status": "stopped",
            "summary": "Stopped.",
            "steps": steps,
            "warnings": warnings,
            "suggestedActions": [],
            "tier": tier,
            "runId": run_id,
            "timings": dict(timings),
        }

    def _run_agent(
        self,
        agent_id: str,
        binary: str,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile,
    ) -> str:
        runners = {"claude": self._run_claude, "agy": self._run_agy, "codex": self._run_codex, "opencode": self._run_opencode}
        runner = runners.get(agent_id)
        if runner is None:
            raise RuntimeError(f"Unsupported coding agent: {agent_id}")
        return runner(binary, prompt, settings, selected_window, cid, steps, warnings, on_delta, profile)

    def _run_fast(
        self,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cid: str,
        steps: list[dict[str, Any]],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile,
    ) -> str:
        """Run the request on the fast engine. Raises HandOff or EngineUnavailable (see fast_engine.py)."""
        assert self.fast is not None
        run_id = getattr(self._local, "run_id", None) or cid
        timings = getattr(self._local, "timings", None)
        plan_only = self._plan_only()
        screen = getattr(self._local, "screen_context", None)

        def record(step: dict[str, Any]) -> None:
            step["index"] = len(steps) + 1
            steps.append(step)

        hands = ScreenHands(
            self._desktop, cid, record=record, status=lambda label: self._desktop.cursor.status(cid, f"{label}…"),
            sleep=self._gate.sleep if self._gate is not None else time.sleep,
        )
        instructions = self.fast_instructions(settings)
        # Overlap cold codex app-server startup with the initial desktop screenshot capture.
        prewarm: threading.Thread | None = None
        if not self.fast.status().get("running"):
            prewarm = threading.Thread(target=self.fast.warm, args=(instructions, settings.fastModel), name="doji-fast-boot", daemon=True)
            prewarm.start()

        t_look = time.perf_counter()
        seen = hands.look()
        if prewarm is not None:
            prewarm.join()
            if not self.fast.available():
                raise EngineUnavailable(self.fast.last_error or "Codex didn't start.")
        parts, pictures = [seen.text], [seen.view.path] if seen.view else []
        if told := self._desktop.privacy.told():
            parts.insert(0, told)
        if callable(self.watch_context_provider):
            try:
                if watch_ctx := str(self.watch_context_provider() or "").strip():
                    parts.append(watch_ctx)
            except Exception:
                pass
        shot = str((screen or {}).get("screenshotPath") or "")
        if screen:
            parts.append(screen_context_prompt_block(screen))
            if shot and Path(shot).exists():
                # What the user was looking at comes first; the newest picture is the one to act on.
                pictures.insert(0, shot)
                parts.append("The first picture is the window the user asked about; the second is the screen now.")
        elif selected_window:
            parts.append(f"The user means this window: {selected_window}")
        if self._guiding():
            parts.append(self._guide_text("point").strip())
        if told := self._game_text():
            parts.append(told.strip())
        parts.append(f"Request: {prompt}")
        if isinstance(timings, dict):
            timings["observeMs"] = round((time.perf_counter() - t_look) * 1000.0, 1)

        usage = UsageAccumulator("codex")
        # Read at the start, not taken from the last run: the user may have used the plan since.
        before: dict[str, Any] = {}
        looking = threading.Thread(target=lambda: before.update(self.fast.read_plan()), name="doji-plan-before", daemon=True)
        timer: threading.Timer | None = None
        if profile.timeout > 0:
            timer = threading.Timer(profile.timeout, self._on_timeout, args=(run_id,))
            timer.daemon = True
            timer.start()
        watchdog = self._start_inactivity_watchdog(run_id, profile.inactivity_timeout)
        ran = False
        try:
            result = self.fast.run(
                "\n\n".join(parts),
                None if plan_only else hands,
                instructions=instructions,
                model=settings.fastModel,
                pictures=pictures,
                fast_lane=settings.fastReplies,
                max_calls=settings.maxSteps,
                stopped=lambda: self._was_cancelled(run_id),
                alive=lambda: self._touch_activity(run_id),
                on_text=on_delta,
                on_ready=looking.start,
            )
            ran = True
        except HandOff:
            ran = True
            raise
        finally:
            if timer is not None:
                timer.cancel()
            if watchdog is not None:
                watchdog.set()
            if ran:
                usage.feed({"type": "turn.completed", "usage": self.fast.last_usage})
                try:
                    self.usage_ledger.record("codex", usage)
                except OSError:
                    pass
                self._finish_plan_probe({"agent": "fast", "thread": looking, "before": before}, usage, None)
        if isinstance(timings, dict):
            timings["modelCalls"] = result.calls + 1
            if result.first_step_ms is not None:
                timings["firstStepMs"] = result.first_step_ms
                timings["medianStepMs"] = round(statistics.median(result.think_ms), 1)
        if not result.ok and not self._was_cancelled(run_id):
            raise RuntimeError(result.summary)
        return result.summary or "Done."

    def _start_plan_probe(self, agent_id: str, binary: str) -> dict[str, Any] | None:
        """Note what's needed to read the plan after the run (see plan_limits.py)."""
        if agent_id not in ("claude", "codex", "agy"):
            return None
        probe: dict[str, Any] = {"agent": agent_id, "binary": binary, "since": time.time(), "before": {}}
        if agent_id in ("agy", "claude"):
            # Both take ~2 s; take the before-reading alongside the run's own startup, from the same source as after.
            def snap() -> None:
                probe["before"] = plan_limits.agy_snapshot(binary) if agent_id == "agy" else plan_limits.claude_reading(binary)

            probe["thread"] = threading.Thread(target=snap, name="doji-plan-before", daemon=True)
            probe["thread"].start()
        return probe

    def _finish_plan_probe(self, probe: dict[str, Any] | None, usage: UsageAccumulator, model: str | None) -> None:
        """Read the after-run plan usage in the background and add Doji's share to the ledger."""
        if probe is None:
            return

        def finish() -> None:
            try:
                if probe["agent"] == "agy":
                    probe["thread"].join(timeout=20)
                    after = plan_limits.agy_snapshot(probe["binary"])
                    plan_limits.feed_agy(usage, probe["before"], after, model)
                elif probe["agent"] == "fast":
                    probe["thread"].join(timeout=10)
                    usage.feed_plan_reading(probe["before"])
                    usage.feed_plan_reading(self.fast.read_plan() or self.fast.plan_limits())
                elif probe["agent"] == "claude":
                    if not usage.limits:   # no plan, or it never got to the model
                        return
                    probe["thread"].join(timeout=20)
                    # Measure from `/usage` before and after only: streamed rate_limit_event truncates while `/usage`
                    # rounds, so mixing them adds a phantom +1% whenever usage sits in the upper half of a percent.
                    plan = UsageAccumulator("claude")
                    plan.feed_plan_reading(probe["before"])
                    plan.feed_plan_reading(plan_limits.claude_reading(probe["binary"]))
                    self.usage_ledger.record_plan("claude", plan)
                    return
                else:
                    plan_limits.feed_codex(usage, probe["since"])
                self.usage_ledger.record_plan(usage.agent, usage)
            except Exception:  # noqa: BLE001 - plan readings are best effort
                pass

        threading.Thread(target=finish, name="doji-plan-after", daemon=True).start()

    def refresh_plan_limits(self, settings: DojiSettings) -> None:
        """Read the plans Doji has used again, because the user uses them too. Once a minute at most."""
        with self._lock:
            if time.monotonic() - self._plans_read_at < PLANS_FRESH_SECONDS:
                return
            self._plans_read_at = time.monotonic()
        known = self.usage_ledger.summary()["limits"]

        def read(agent: str) -> None:
            usage = UsageAccumulator(agent)
            if agent == "codex":
                usage.feed_plan_reading(self.fast.read_plan(start_with=settings.fastModel))
            elif binary := shutil.which(agent):
                if agent == "claude":
                    usage.feed_plan_reading(plan_limits.claude_reading(binary))
                else:
                    groups = plan_limits.agy_snapshot(binary)
                    usage.plan_group = str((known.get(agent) or {}).get("group") or "")
                    if not usage.plan_group and (first := plan_limits.pick_agy_group({}, groups, "")):
                        usage.plan_group = groups[first]["name"]
                    for group in groups.values():
                        if group["name"] == usage.plan_group:
                            usage.feed_plan_reading(group["windows"])
            try:
                self.usage_ledger.record_plan(agent, usage)
            except OSError:
                pass

        readers = [threading.Thread(target=read, args=(a,), name=f"doji-plan-{a}", daemon=True) for a in ("claude", "codex", "agy") if a in known or self._wanted(a, settings)]
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join(timeout=25)

    def _wanted(self, agent: str, settings: DojiSettings) -> bool:
        """A plan Doji hasn't used yet is read too when jobs may go to it."""
        return self.reads_plans and settings.planChoice != "mine" and bool(shutil.which(agent)) and (agent != "codex" or self.fast is not None) and sign_in_seen(agent)

    def _write_mcp_config(self, cursor_id: str) -> Path:
        base_url = self._base_url_provider() or ""
        cfg = {
            "mcpServers": {
                "doji": {
                    "command": sys.executable,
                    "args": ["-m", "doji_linux.mcp_server"],
                    "env": {
                        "PYTHONPATH": str(REPO_ROOT),
                        "DOJI_BASE_URL": base_url,
                        "DOJI_CURSOR_ID": cursor_id,
                    },
                }
            }
        }
        fd, tmp_name = tempfile.mkstemp(prefix="doji-mcp-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        return Path(tmp_name)

    def _run_claude(
        self,
        binary: str,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile | None = None,
    ) -> str:
        profile = profile or tier_profile(classify_tier(prompt), settings)
        full_prompt, _ = self.build_context_prompt(prompt, selected_window, settings, include_http_hint=False, tier=profile.tier)
        mcp_path = self._write_mcp_config(cid)
        try:
            perm_mode = "auto" if settings.safetyMode != "unrestricted" else "bypassPermissions"
            if self._plan_only():
                perm_mode = "plan"
            cmd = [
                binary,
                "-p",
                "--output-format",
                "stream-json",
                "--verbose",
                "--mcp-config",
                str(mcp_path),
                # Only load Doji's MCP server: skipping the user's global MCP servers saves ~1.8s startup
                # and ~6.5k context tokens per run.
                "--strict-mcp-config",
                # Pre-approve every Doji desktop tool so headless (-p) runs never stall on a permission check.
                "--allowedTools",
                "mcp__doji",
                *(["--disallowedTools", "Bash,Edit,Write,NotebookEdit"] if self._guiding() else []),
                "--permission-mode",
                perm_mode,
                # Claude's own shell commands go past Doji's guard too.
                "--settings",
                hook_settings(self._base_url_provider() or "", str(files.folder) if (files := getattr(self._local, "files", None)) else ""),
                "--append-system-prompt",
                self.system_prompt(profile.tier, settings),
            ]
            if on_delta is not None:
                # Token-level deltas so the answer fills in live instead of per finished message.
                cmd.append("--include-partial-messages")
            if profile.model:
                cmd.extend(["--model", profile.model])
            if profile.resume and self._session_ids.get("claude"):
                cmd.extend(["--resume", self._session_ids["claude"]])
            cmd.append(full_prompt)

            return self._stream_ndjson_cli(
                cmd=cmd,
                cwd=settings.workspaceDir,
                agent_key="claude",
                cid=cid,
                steps=steps,
                warnings=warnings,
                timeout=profile.timeout,
                inactivity_timeout=profile.inactivity_timeout,
                on_delta=on_delta,
                capture_session=profile.resume or not settings.persistSession,
            )
        finally:
            mcp_path.unlink(missing_ok=True)

    def _run_agy(
        self,
        binary: str,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile | None = None,
    ) -> str:
        profile = profile or tier_profile(classify_tier(prompt), settings)
        full_prompt, _ = self.build_context_prompt(prompt, selected_window, settings, include_http_hint=True, tier=profile.tier)

        # Use a warm persistent stream-json worker for one-off answer/quick turns to skip CLI cold start.
        if settings.warmWorker and not profile.resume and not self._read_only():
            try:
                warm_result = self._run_agy_warm(
                    binary=binary,
                    raw_prompt=prompt,
                    full_prompt=full_prompt,
                    settings=settings,
                    cid=cid,
                    steps=steps,
                    warnings=warnings,
                    on_delta=on_delta,
                    profile=profile,
                )
                if warm_result is not None:
                    return warm_result
            except _WarmWorkerBroken:
                # Worker exited unexpectedly before finishing; fall back cleanly to one-shot invocation.
                pass

        combined = f"{self.system_prompt(profile.tier, settings, has_mcp=False)}\n\n{full_prompt}"
        cmd = [
            binary,
            "--output-format",
            "stream-json",
            "--mode",
            "plan" if self._read_only() else "auto",
            "--disable-slash-commands",
        ]
        if settings.safetyMode != "confirm_destructive" and not self._read_only():
            cmd.append("--dangerously-skip-permissions")
        if profile.model:
            cmd.extend(["--model", profile.model])
        if profile.agy_effort:
            cmd.extend(["--effort", profile.agy_effort])
        if profile.resume and self._session_ids.get("agy"):
            cmd.extend(["--conversation", self._session_ids["agy"]])
        cmd.extend(["-p", combined])

        return self._stream_ndjson_cli(
            cmd=cmd,
            cwd=settings.workspaceDir,
            agent_key="agy",
            cid=cid,
            steps=steps,
            warnings=warnings,
            timeout=profile.timeout,
            inactivity_timeout=profile.inactivity_timeout,
            on_delta=on_delta,
            capture_session=profile.resume or not settings.persistSession,
        )

    def _run_agy_warm(
        self,
        *,
        binary: str,
        raw_prompt: str,
        full_prompt: str,
        settings: DojiSettings,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile,
    ) -> str | None:
        """Run one turn on a warm persistent `agy --input-format stream-json` worker.

        Returns None when the warm worker is busy (caller should run one-shot).
        Raises _WarmWorkerBroken if the worker crashed mid-turn so caller can retry one-shot.
        """
        key, cmd, workdir, env = self._agy_warm_spec(binary, settings, profile, cid=cid)
        worker, is_warm_hit = self._acquire_warm_agy(key=key, cmd=cmd, workdir=workdir, env=env)
        if worker is None:
            return None

        timings = getattr(self._local, "timings", None)
        if isinstance(timings, dict):
            timings["warmWorker"] = 1.0 if is_warm_hit else 0.0

        run_id = getattr(self._local, "run_id", None) or cid
        self._attach_proc(run_id, worker.proc)
        self._desktop.cursor.thinking(cid, "Thinking (agy warm)..." if is_warm_hit else "Thinking (agy)...")

        if worker.turns == 0:
            # Seed the warm worker once with the quick-tier system prompt (covers both answer and quick turns).
            turn_text = f"{self.system_prompt('quick', settings, has_mcp=False)}\n\n{full_prompt}"
        elif is_follow_up_reply(raw_prompt):
            turn_text = f"[Follow-up to your previous turn]\n{full_prompt}"
        else:
            turn_text = f"[New independent quick request]\n{full_prompt}"

        timer: threading.Timer | None = None
        if profile.timeout > 0:
            timer = threading.Timer(float(profile.timeout), self._on_timeout, args=(run_id,))
            timer.daemon = True
            timer.start()
        inactivity_stop = self._start_inactivity_watchdog(run_id, profile.inactivity_timeout)

        t_turn0 = time.perf_counter()
        final_result = ""
        problem = ""
        accumulated_text: list[str] = []
        stream_state: dict[str, Any] = {"partial": False}
        got_result = False
        broken = False

        try:
            assert worker.proc.stdin is not None and worker.proc.stdout is not None
            payload = json.dumps({"event": "user", "message": {"content": turn_text}}, ensure_ascii=False)
            worker.proc.stdin.write(payload + "\n")
            worker.proc.stdin.flush()

            for raw_line in worker.proc.stdout:
                self._touch_activity(run_id)
                line = raw_line.strip()
                if not line:
                    continue
                if isinstance(timings, dict) and "firstEventMs" not in timings:
                    timings["firstEventMs"] = round((time.perf_counter() - t_turn0) * 1000.0, 1)
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                prev_acc = len(accumulated_text)
                prev_steps = len(steps)
                self._consume_stream_event(
                    event=event,
                    agent_key="agy",
                    cid=cid,
                    steps=steps,
                    accumulated_text=accumulated_text,
                    on_delta=on_delta,
                    stream_state=stream_state,
                )
                if isinstance(timings, dict) and "firstTokenMs" not in timings and (
                    len(accumulated_text) > prev_acc or len(steps) > prev_steps
                ):
                    timings["firstTokenMs"] = round((time.perf_counter() - t_turn0) * 1000.0, 1)

                if event.get("event") == "result" and isinstance(event.get("result"), dict):
                    got_result = True
                    res_obj = event["result"]
                    if settings.persistSession:
                        if sid := extract_session_id(event):
                            with self._lock:
                                self._session_ids["agy"] = sid
                    resp_text = res_obj.get("response")
                    if isinstance(resp_text, str) and resp_text.strip():
                        final_result = resp_text.strip()
                    if res_obj.get("status") not in (None, "SUCCESS") and not final_result:
                        problem = str(res_obj.get("error") or res_obj.get("status"))
                    break
        except (BrokenPipeError, OSError):
            broken = True
        finally:
            if timer is not None:
                timer.cancel()
            if inactivity_stop is not None:
                inactivity_stop.set()
            # Detach proc from per-run state before releasing worker so late cancels don't kill an idle worker.
            with self._lock:
                st = self._runs.get(run_id)
                if st is not None and st.proc is worker.proc:
                    st.proc = None

            cancelled_or_timed_out = self._was_cancelled(run_id) or self._was_timed_out(run_id)
            if broken or not got_result or cancelled_or_timed_out or worker.proc.poll() is not None:
                worker.in_use = False
                self._close_warm_agy(worker)
            else:
                worker.turns += 1
                worker.last_used_at = time.time()
                worker.in_use = False
                if worker.turns >= WARM_WORKER_MAX_TURNS:
                    self._close_warm_agy(worker)

        if not got_result:
            if self._was_cancelled(run_id) or self._was_timed_out(run_id):
                return ""
            raise _WarmWorkerBroken("Warm agy worker exited before emitting a result event.")
        if problem and not cancelled_or_timed_out:
            raise RuntimeError(problem)

        if final_result:
            return final_result
        if accumulated_text:
            return "".join(accumulated_text).strip()
        return "Completed."

    def _run_codex(
        self,
        binary: str,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile | None = None,
    ) -> str:
        profile = profile or tier_profile(classify_tier(prompt), settings)
        full_prompt, shot_path = self.build_context_prompt(prompt, selected_window, settings, include_http_hint=True, tier=profile.tier)
        resume_id = self._session_ids.get("codex") if profile.resume else None
        # A resumed thread already holds Doji's instructions from its first turn; resend only the request.
        combined = full_prompt if resume_id else f"{self.system_prompt(profile.tier, settings)}\n\n{full_prompt}"
        base_url = self._base_url_provider() or ""
        cmd = [binary, "exec", *(["resume"] if resume_id else []), "--json"]
        cmd += [
            # Doji runs in workspaceDir (default: $HOME), which is usually not a git repo.
            "--skip-git-repo-check",
            *(["-c", 'sandbox_mode="read-only"'] if self._read_only() else codex_sandbox_args(settings.safetyMode)),
            "-c",
            f'mcp_servers.doji.command="{sys.executable}"',
            "-c",
            'mcp_servers.doji.args=["-m","doji_linux.mcp_server"]',
            "-c",
            f'mcp_servers.doji.env.PYTHONPATH="{REPO_ROOT}"',
            "-c",
            f'mcp_servers.doji.env.DOJI_BASE_URL="{base_url}"',
            "-c",
            f'mcp_servers.doji.env.DOJI_CURSOR_ID="{cid}"',
            # Pre-approve Doji's own desktop tools (as --allowedTools mcp__doji does for Claude).
            # Without this, sandboxed headless runs refuse every Doji tool call: "MCP tool call
            # requires approval, but approval policy is never". Shell commands stay sandboxed.
            "-c",
            'mcp_servers.doji.default_tools_approval_mode="approve"',
        ]
        if shot_path and Path(shot_path).exists():
            cmd.extend(["-i", shot_path])
        if profile.model:
            cmd.extend(["-c", f'model="{profile.model}"'])
        if profile.effort:
            cmd.extend(["-c", f'model_reasoning_effort="{profile.effort}"'])
        # `--` stops variadic `-i <FILE>...` from swallowing the prompt as an image path.
        cmd.extend(["--", *([resume_id] if resume_id else []), combined])
        return self._stream_ndjson_cli(
            cmd=cmd,
            cwd=settings.workspaceDir,
            agent_key="codex",
            cid=cid,
            steps=steps,
            warnings=warnings,
            timeout=profile.timeout,
            inactivity_timeout=profile.inactivity_timeout,
            on_delta=on_delta,
            capture_session=profile.resume or not settings.persistSession,
        )

    def _run_opencode(
        self,
        binary: str,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        on_delta: Callable[[str], None] | None,
        profile: TierProfile | None = None,
    ) -> str:
        profile = profile or tier_profile(classify_tier(prompt), settings)
        full_prompt, shot_path = self.build_context_prompt(prompt, selected_window, settings, include_http_hint=True, tier=profile.tier)
        combined = f"{self.system_prompt(profile.tier, settings, has_mcp=False)}\n\n{full_prompt}"
        # Planning uses opencode's built-in read-only "plan" agent and no auto-approval.
        cmd = [binary, "run", "--format", "json", *(["--agent", "plan"] if self._read_only() else ["--auto"])]
        if shot_path and Path(shot_path).exists():
            cmd.extend(["--file", shot_path])
        if profile.model:
            cmd.extend(["--model", profile.model])
        if profile.resume and self._session_ids.get("opencode"):
            cmd.extend(["--session", self._session_ids["opencode"]])
        cmd.append(combined)
        return self._stream_ndjson_cli(
            cmd=cmd,
            cwd=settings.workspaceDir,
            agent_key="opencode",
            cid=cid,
            steps=steps,
            warnings=warnings,
            timeout=profile.timeout,
            inactivity_timeout=profile.inactivity_timeout,
            on_delta=on_delta,
            capture_session=profile.resume or not settings.persistSession,
        )

    def _stream_ndjson_cli(
        self,
        *,
        cmd: list[str],
        cwd: str,
        agent_key: str,
        cid: str,
        steps: list[dict[str, Any]],
        warnings: list[str],
        timeout: int,
        inactivity_timeout: int = 0,
        on_delta: Callable[[str], None] | None,
        capture_session: bool = True,
    ) -> str:
        workdir = cwd if Path(cwd).is_dir() else str(Path.home())
        env = agent_environment(bool(self._desktop.privacy.app()))
        env["DOJI_BASE_URL"] = self._base_url_provider() or ""
        env["DOJI_CURSOR_ID"] = cid
        if agent_key == "claude":
            # Doji's ~30 tools are small enough to load up front; deferring them behind ToolSearch
            # costs an extra model round trip (~1-2s) before the first desktop action.
            env.setdefault("ENABLE_TOOL_SEARCH", "false")

        self._desktop.cursor.thinking(cid, f"Thinking ({agent_key})...")
        t_cli0 = time.perf_counter()
        timings = getattr(self._local, "timings", None)
        proc = subprocess.Popen(
            cmd,
            cwd=workdir,
            env=env,
            # Never inherit an open stdin: `claude -p` waits 3s for piped stdin data otherwise.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        run_id = getattr(self._local, "run_id", None) or cid
        self._attach_proc(run_id, proc)

        timer: threading.Timer | None = None
        if timeout > 0:
            timer = threading.Timer(float(timeout), self._on_timeout, args=(run_id,))
            timer.daemon = True
            timer.start()
        inactivity_stop = self._start_inactivity_watchdog(run_id, inactivity_timeout)

        final_result = ""
        problem = ""
        accumulated_text: list[str] = []
        plain_lines: list[str] = []
        stream_state: dict[str, Any] = {"partial": False}

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                self._touch_activity(run_id)
                line = raw_line.strip()
                if not line:
                    continue
                if isinstance(timings, dict) and "firstEventMs" not in timings:
                    timings["firstEventMs"] = round((time.perf_counter() - t_cli0) * 1000.0, 1)
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    plain_lines.append(line)
                    if on_delta:
                        on_delta("\n".join(plain_lines))
                    continue

                prev_acc = len(accumulated_text)
                prev_steps = len(steps)
                self._consume_stream_event(
                    event=event,
                    agent_key=agent_key,
                    cid=cid,
                    steps=steps,
                    accumulated_text=accumulated_text,
                    on_delta=on_delta,
                    stream_state=stream_state,
                )
                if isinstance(timings, dict) and "firstTokenMs" not in timings and (
                    len(accumulated_text) > prev_acc or len(steps) > prev_steps
                ):
                    timings["firstTokenMs"] = round((time.perf_counter() - t_cli0) * 1000.0, 1)
                # Capture session / conversation ID for persistent Cowork turns
                # Only task-tier runs update the resumable session, so quick one-offs never replace it.
                sid = extract_session_id(event) if capture_session else None
                if sid:
                    with self._lock:
                        self._session_ids[agent_key] = str(sid)
                # Not signed in, at its limit, no answer from its servers: that comes as a result too.
                if event.get("type") == "result":
                    if isinstance(event.get("result"), str):
                        final_result = event["result"].strip()
                    if event.get("is_error"):
                        problem = final_result or "; ".join(map(str, event.get("errors") or [])) or "it ended with an error."
                elif event.get("event") == "result" and isinstance(event.get("result"), dict):
                    resp_text = event["result"].get("response")
                    if isinstance(resp_text, str) and resp_text.strip():
                        final_result = resp_text.strip()
                    if event["result"].get("status") == "ERROR":
                        problem = str(event["result"].get("error") or final_result or "it ended with an error.")

            stderr_text = proc.stderr.read().strip() if proc.stderr else ""
            rc = proc.wait(timeout=10.0)
            if problem and not self._was_cancelled(run_id):
                raise RuntimeError(problem)
            if rc != 0 and not final_result and not accumulated_text and not self._was_cancelled(run_id):
                raise RuntimeError(stderr_text or f"{agent_key} exited with code {rc}.")
            if stderr_text and rc != 0:
                warnings.append(stderr_text[:400])
        finally:
            if timer is not None:
                timer.cancel()
            if inactivity_stop is not None:
                inactivity_stop.set()

        if final_result:
            return final_result
        if stream_state.get("last_message"):
            return str(stream_state["last_message"])
        if accumulated_text:
            return "".join(accumulated_text).strip()
        if plain_lines:
            return "\n".join(plain_lines).strip()
        return "Completed."

    def _consume_stream_event(
        self,
        *,
        event: dict[str, Any],
        agent_key: str,
        cid: str,
        steps: list[dict[str, Any]],
        accumulated_text: list[str],
        on_delta: Callable[[str], None] | None,
        stream_state: dict[str, Any] | None = None,
    ) -> None:
        state = stream_state if stream_state is not None else {"partial": False}
        usage = getattr(self._local, "usage", None)
        if usage is not None:
            usage.feed(event)
        raw_type = event.get("type") or event.get("event") or ""
        etype = raw_type if isinstance(raw_type, str) else ""

        # Claude --include-partial-messages token deltas
        if etype == "stream_event":
            inner = event.get("event") or {}
            delta = inner.get("delta") if isinstance(inner, dict) else None
            if isinstance(delta, dict) and delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                state["partial"] = True
                accumulated_text.append(delta["text"])
                if on_delta:
                    on_delta("".join(accumulated_text))
            elif isinstance(inner, dict) and inner.get("type") == "message_start" and accumulated_text and accumulated_text[-1] != "\n\n":
                # Separate consecutive assistant turns ("Opening Edge…" / "Done.") in the live answer.
                accumulated_text.append("\n\n")
            return

        # Antigravity (agy) stream-json step_update events
        if etype == "step_update":
            su = event.get("step_update") or {}
            if isinstance(su, dict):
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    accumulated_text.append(delta)
                    if on_delta:
                        on_delta("".join(accumulated_text))
                step_type = str(su.get("step_type") or "")
                tool_name = str(su.get("tool_name") or su.get("name") or "")
                step_idx = su.get("step_index")
                if tool_name and su.get("state") == "ACTIVE":
                    idx = len(steps) + 1
                    label = _pretty_tool_label(tool_name, idx)
                    self._desktop.cursor.status(cid, label)
                    steps.append(
                        {
                            "index": idx,
                            "tool": tool_name.split("__")[-1],
                            "ok": True,
                            "summary": label,
                            "targetWindow": None,
                            "request": step_type,
                            "args": {},
                            "responsePreview": None,
                            "_stepIndex": step_idx,
                        }
                    )
                elif su.get("state") == "DONE" and isinstance(su.get("tool_info"), dict):
                    tinfo = su["tool_info"]
                    tname = str(tinfo.get("name") or tool_name or "")
                    params = tinfo.get("parameters") if isinstance(tinfo.get("parameters"), dict) else {}
                    ok = not bool(tinfo.get("error"))
                    matched_step = None
                    if step_idx is not None:
                        for st in reversed(steps):
                            if st.get("_stepIndex") == step_idx:
                                matched_step = st
                                break
                    if matched_step is not None:
                        matched_step["args"] = dict(params)
                        matched_step["ok"] = ok
                        if params:
                            matched_step["request"] = json.dumps(params, ensure_ascii=False)[:240]
                    elif tname:
                        idx = len(steps) + 1
                        label = _pretty_tool_label(tname, idx)
                        steps.append(
                            {
                                "index": idx,
                                "tool": tname.split("__")[-1],
                                "ok": ok,
                                "summary": label,
                                "targetWindow": params.get("window") if isinstance(params, dict) else None,
                                "request": json.dumps(params, ensure_ascii=False)[:240] if params else step_type,
                                "args": dict(params),
                                "responsePreview": None,
                            }
                        )
            return

        # Claude assistant message blocks. One with an error is the problem in words, which the result repeats.
        if etype == "assistant":
            if event.get("error"):
                return
            msg = event.get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "tool_use":
                        tname = str(block.get("name") or "tool")
                        tinput = block.get("input") or {}
                        idx = len(steps) + 1
                        label = _pretty_tool_label(tname, idx)
                        self._desktop.cursor.status(cid, label)
                        steps.append(
                            {
                                "index": idx,
                                "tool": tname.split("__")[-1],
                                "ok": True,
                                "summary": label,
                                "targetWindow": tinput.get("window") if isinstance(tinput, dict) else None,
                                "request": json.dumps(tinput, ensure_ascii=False)[:240] if isinstance(tinput, dict) else str(tinput)[:240],
                                "args": dict(tinput) if isinstance(tinput, dict) else {},
                                "responsePreview": None,
                            }
                        )
                    elif btype == "text" and isinstance(block.get("text"), str) and not state["partial"]:
                        chunk = block["text"]
                        accumulated_text.append(chunk)
                        if on_delta:
                            on_delta("".join(accumulated_text))

        # Generic delta / text events (codex, opencode, stream-json variants)
        elif etype in ("content_block_delta", "text", "message", "item.completed"):
            text = (
                (event.get("delta") or {}).get("text")
                or event.get("text")
                or (event.get("item") or {}).get("text")
                or ""
            )
            item = event.get("item")
            if isinstance(text, str) and text:
                if etype == "item.completed":
                    # Codex sends each finished message whole ("Saving that…", then the answer).
                    # Keep them apart in the live answer, and remember the last one: per AGENT.md
                    # the final message is the summary.
                    if accumulated_text and accumulated_text[-1] != "\n\n":
                        accumulated_text.append("\n\n")
                    if not isinstance(item, dict) or item.get("type") in (None, "agent_message", "message"):
                        state["last_message"] = text.strip()
                accumulated_text.append(text)
                if on_delta:
                    on_delta("".join(accumulated_text))
            if isinstance(item, dict) and item.get("type") in ("command_execution", "mcp_tool_call"):
                tname = str(item.get("tool") or item.get("command") or item.get("type"))
                idx = len(steps) + 1
                label = _pretty_tool_label(tname, idx)
                self._desktop.cursor.status(cid, label)
                steps.append(
                    {
                        "index": idx,
                        "tool": tname[:60],
                        "ok": True,
                        "summary": label,
                        "targetWindow": None,
                        "request": str(item.get("command") or item.get("arguments") or "")[:240],
                        "responsePreview": str(item.get("aggregated_output") or "")[:240] or None,
                    }
                )

    def _run_openai_compatible_api(
        self,
        prompt: str,
        settings: DojiSettings,
        selected_window: str | None,
        cursor: dict[str, Any] | None,
        on_delta: Callable[[str], None] | None,
    ) -> dict[str, Any]:
        """Optional OpenAI-compatible / Ollama endpoint fallback when user chooses backend='api'."""
        if not settings.apiBaseURL or not settings.apiModel:
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "unavailable",
                "summary": "Doji doesn't know which model to ask. Choose its address and name in the settings.",
                "steps": [],
                "warnings": [],
                "suggestedActions": [],
            }

        session = self._desktop.cursor.begin_run(cursor)
        cid = session["id"]
        self._desktop.cursor.thinking(cid, f"Thinking ({settings.apiModel})...")
        tier = self.effective_tier(prompt)
        full_prompt, _ = self.build_context_prompt(prompt, selected_window, settings, include_http_hint=False, tier=tier)

        url = f"{settings.apiBaseURL.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        api_key = os.environ.get(settings.apiKeyEnvVar or "OPENAI_API_KEY", "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        body = {
            "model": settings.apiModel,
            "messages": [
                {"role": "system", "content": self.system_prompt(tier, settings)},
                {"role": "user", "content": full_prompt},
            ],
            "temperature": 0.2,
        }
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        api_timeout = None if int(settings.timeoutSeconds) <= 0 else float(settings.timeoutSeconds)
        try:
            with urllib.request.urlopen(req, timeout=api_timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = (
                (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or "Completed."
            ).strip()
            if on_delta:
                on_delta(text)
            self._desktop.cursor.finish_run(cid, ok=True, summary=text)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "status": "completed",
                "summary": text,
                "steps": [],
                "warnings": [],
                "suggestedActions": [],
            }
        except (urllib.error.URLError, Exception) as exc:
            msg = str(exc)
            self._desktop.cursor.failure(cid, msg)
            self._desktop.cursor.finish_run(cid, ok=False, summary=msg)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "failed",
                "summary": f"Optional API request failed: {msg}",
                "steps": [],
                "warnings": [msg],
                "suggestedActions": [],
            }
