"""Persisted settings and coding-agent backend discovery for Doji."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .branding import CONTRACT_VERSION, IS_MAC, settings_path
from .linux.stt import language_codes

SUPPORTED_CODING_AGENTS = ("claude", "agy", "codex", "opencode")
AGENT_NAMES = {"claude": "Claude", "agy": "Antigravity", "codex": "Codex", "opencode": "OpenCode"}
ADD_AGENT = "curl -fsSL https://claude.ai/install.sh | bash" if IS_MAC else "omarchy install ai cli claude"
AGENT_SIGN_IN = {"claude": "claude auth login", "agy": "agy", "codex": "codex login", "opencode": "opencode auth login"}
SUPPORTED_BACKENDS = ("coding_agent", "api", "instant")
SUPPORTED_SAFETY_MODES = ("auto_with_guardrails", "confirm_destructive", "unrestricted")
SUPPORTED_INTERACTION_MODES = ("end_user", "fast")
SUPPORTED_VOICE_MODES = ("off", "summaries", "actions")
SUPPORTED_TTS_ENGINES = ("auto", "piper", "kokoro", "system", "espeak-ng")
# Who does work on the screen: the fast engine when Codex is signed in, or always the coding agent.
SUPPORTED_SCREEN_ENGINES = ("fast", "agent")
# Where Doji's mark sits at the top of the screen. Dragging it there changes this.
SUPPORTED_COMPANION_POSITIONS = ("left", "center", "right")
# What Doji does when the user uses the mouse or keyboard between two of its steps: wait until they rest, or pause.
SUPPORTED_INTERRUPTIONS = ("wait", "pause")
SUPPORTED_PLAN_CHOICES = ("most", "low", "mine")
# When runs started from the shell show their plan first: never, multi-step or risky ones, or always.
SUPPORTED_PREVIEW_MODES = ("off", "multi_step", "always")


def detect_coding_agents() -> list[dict[str, Any]]:
    """Every agent Doji can use, the preferred ones first, and whether it is installed."""
    found = []
    for agent in SUPPORTED_CODING_AGENTS:
        path = shutil.which(agent)
        found.append({"id": agent, "name": AGENT_NAMES[agent], "binary": agent, "path": path, "available": path is not None})
    return found


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _in_keychain(name: str) -> bool:
    """Is there an entry with this name? Looking for it doesn't read it, so macOS doesn't ask the user."""
    try:
        return subprocess.run(["/usr/bin/security", "find-generic-password", "-s", name], capture_output=True, timeout=3.0, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def sign_in_found(agent: str) -> bool:
    """True when the agent's sign-in or key is where its program keeps it."""
    if agent == "claude":
        kept = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / ".credentials.json"
        if kept.exists() or any(os.environ.get(name) for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")):
            return True
        # On a Mac it is in the keychain; with a folder of its own, under another name.
        return IS_MAC and not os.environ.get("CLAUDE_CONFIG_DIR") and _in_keychain("Claude Code-credentials")
    return agent == "codex" and ((codex_home() / "auth.json").exists() or bool(os.environ.get("OPENAI_API_KEY")))


def agent_signed_in(agent: str) -> bool | None:
    """Like sign_in_found, but asks the program when there is nothing to find. None: it can't be seen from outside."""
    ask = {"claude": (["claude", "auth", "status"], '"loggedIn": true'), "codex": (["codex", "login", "status"], "Logged in")}
    if sign_in_found(agent):
        return True
    if agent not in ask:
        return None
    command, yes = ask[agent]
    try:
        said = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=8.0, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return yes in said.stdout + said.stderr


def default_coding_agent() -> str:
    """The first installed agent with a sign-in, else the first installed one."""
    installed = [str(entry["id"]) for entry in detect_coding_agents() if entry["available"]]
    return next(filter(sign_in_found, installed), installed[0] if installed else "claude")


@dataclass
class DojiSettings:
    # Primary brain: coding agent CLI first; API strictly optional
    backend: str = "coding_agent"  # coding_agent | api | instant
    # Each kind of work has its own agent and model; an empty model is the agent's own default.
    # Bigger jobs ('task' tier): files, code, research.
    codingAgent: str = field(default_factory=default_coding_agent)  # claude | agy | codex | opencode
    codingAgentModel: str = ""
    # Short jobs ('answer' and 'quick' tier); no agent = the same as for bigger jobs.
    quickAgent: str = ""
    quickModel: str = ""
    workspaceDir: str = field(default_factory=lambda: str(Path.home()))
    # Work on the screen goes to the fast engine (one Codex conversation kept open) when Codex is
    # installed and signed in, else to screenAgent; no screenAgent = like any other job of that size.
    screenEngine: str = "fast"  # fast | agent
    fastModel: str = "gpt-6.1-terra"
    screenAgent: str = ""
    screenModel: str = ""
    # Codex's faster lane for the fast engine: the first step comes about a third sooner, and the
    # ChatGPT plan is used up faster. Never used with an API key, where it costs extra money.
    fastReplies: bool = True
    # Whose plan pays: the one with the most room, another one only when the chosen one runs low, or always the chosen one.
    planChoice: str = "most"  # most | low | mine
    # Copy files before a job, so Undo can put them back (file_undo.py).
    keepFiles: bool = True
    persistSession: bool = True
    warmWorker: bool = True  # keep a warm stream-json CLI worker alive for quick/answer turns
    safetyMode: str = "auto_with_guardrails"  # auto_with_guardrails | confirm_destructive | unrestricted
    interactionMode: str = "end_user"  # end_user | fast
    whenInterrupted: str = "wait"  # wait | pause
    # Private mode: the window class of the one app the agent may see and use; empty = every app.
    privateApp: str = ""
    previewMode: str = "multi_step"  # off | multi_step | always (plan preview before acting)
    # Ask the coding agent for its plan before multi-step tasks (an extra agent call per task).
    agentPlanPreview: bool = False
    maxSteps: int = 32
    timeoutSeconds: int = 0  # 0 = unlimited (run until done or manually stopped)
    inactivityTimeoutSeconds: int = 0  # 0 = disabled; optional stall safeguard when no output arrives

    # Optional OpenAI-compatible / Ollama API fallback (disabled by default)
    apiEnabled: bool = False
    apiBaseURL: str = "http://127.0.0.1:11434/v1"
    apiModel: str = ""
    apiKeyEnvVar: str = "OPENAI_API_KEY"

    # Audio / Voice Output
    soundEffectsEnabled: bool = True
    voiceOutputEnabled: bool = False
    voiceMode: str = "off"  # off | summaries | actions
    ttsEngine: str = "auto"  # auto | piper | kokoro | system (the Mac's own) | espeak-ng
    ttsVoice: str = "auto"
    ttsSpeed: float = 1.0
    # The languages the user speaks to Doji ("en", "tl"); empty = the ones chosen in script/setup_speech.sh.
    voiceLanguages: list[str] = field(default_factory=list)

    # UI preferences
    hotkey: str = "SUPER + SHIFT + A"
    companionPosition: str = "center"  # left | center | right
    nextMoves: bool = False  # offer a few next requests on an answer ("Want a next move?")

    def use_only(self, agent: str) -> None:
        """This agent does everything. Another agent's models mean nothing to it."""
        if (self.quickAgent or self.codingAgent) != agent:
            self.quickAgent = self.quickModel = ""
        if self.codingAgent != agent:
            self.codingAgent, self.codingAgentModel = agent, ""
        self.screenEngine, self.screenAgent, self.screenModel = "agent", "", ""
        self.planChoice = "mine"


# The settings with an agent, and the one with its model.
AGENT_AND_MODEL = (("codingAgent", "codingAgentModel"), ("quickAgent", "quickModel"), ("screenAgent", "screenModel"))


def _pair_up(data: dict[str, Any]) -> None:
    """A model always belongs to an agent. Before there was a quickAgent, quickModel belonged to codingAgent."""
    for agent, model in AGENT_AND_MODEL:
        data[model] = str(data[model]).strip()
        if agent != "codingAgent" and data[agent] not in SUPPORTED_CODING_AGENTS:
            data[agent] = ""
    if data["quickModel"] and not data["quickAgent"]:
        data["quickAgent"] = data["codingAgent"]
    if not data["screenAgent"]:
        data["screenModel"] = ""


class SettingsStore:
    """Thread-safe JSON-backed settings store at ~/.config/doji/settings.json."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or settings_path()
        self._lock = threading.RLock()
        self._settings = self._load()

    def _load(self) -> DojiSettings:
        defaults = DojiSettings()
        if not self._path.exists():
            return defaults
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return defaults
        if not isinstance(raw, dict):
            return defaults

        data = asdict(defaults)
        for key in data:
            if key in raw and raw[key] is not None:
                data[key] = raw[key]

        _pair_up(data)
        # Ensure codingAgent falls back to an installed CLI if configured one is missing
        installed = {a["id"] for a in detect_coding_agents() if a["available"]}
        for agent, model in AGENT_AND_MODEL[1:]:
            if installed and data[agent] not in installed:
                data[agent] = data[model] = ""
        if data["codingAgent"] not in SUPPORTED_CODING_AGENTS or (
            installed and data["codingAgent"] not in installed
        ):
            data["codingAgent"], data["codingAgentModel"] = default_coding_agent(), ""
        if data["backend"] not in SUPPORTED_BACKENDS:
            data["backend"] = "coding_agent"
        if data["safetyMode"] not in SUPPORTED_SAFETY_MODES:
            data["safetyMode"] = "auto_with_guardrails"
        if data["interactionMode"] not in SUPPORTED_INTERACTION_MODES:
            data["interactionMode"] = "end_user"
        if data["whenInterrupted"] not in SUPPORTED_INTERRUPTIONS:
            data["whenInterrupted"] = "wait"
        if data["planChoice"] not in SUPPORTED_PLAN_CHOICES:
            data["planChoice"] = defaults.planChoice
        data["keepFiles"] = bool(data["keepFiles"])
        if data["ttsEngine"] not in SUPPORTED_TTS_ENGINES:
            data["ttsEngine"] = "auto"
        if data["previewMode"] not in SUPPORTED_PREVIEW_MODES:
            data["previewMode"] = "multi_step"
        if data["screenEngine"] not in SUPPORTED_SCREEN_ENGINES:
            data["screenEngine"] = defaults.screenEngine
        if not isinstance(data["fastModel"], str) or not data["fastModel"].strip():
            data["fastModel"] = defaults.fastModel
        data["fastReplies"] = bool(data["fastReplies"])
        if data["companionPosition"] not in SUPPORTED_COMPANION_POSITIONS:
            data["companionPosition"] = "center"
        data["nextMoves"] = bool(data["nextMoves"])
        data["privateApp"] = str(data["privateApp"]).strip()
        data["voiceLanguages"] = language_codes(data["voiceLanguages"])
        if data["voiceMode"] not in SUPPORTED_VOICE_MODES:
            data["voiceMode"] = "actions" if data["voiceOutputEnabled"] else "off"
        # Keep legacy voiceOutputEnabled synchronized with voiceMode
        if "voiceMode" not in raw:
            data["voiceMode"] = "actions" if data["voiceOutputEnabled"] else "off"
        else:
            data["voiceOutputEnabled"] = data["voiceMode"] != "off"
        return DojiSettings(**data)

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(self._settings), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def get(self) -> DojiSettings:
        with self._lock:
            return DojiSettings(**asdict(self._settings))

    def update(self, patch: dict[str, Any]) -> DojiSettings:
        with self._lock:
            data = asdict(self._settings)
            for agent, model in AGENT_AND_MODEL:
                if patch.get(agent) in SUPPORTED_CODING_AGENTS + ("",) and patch[agent] != data[agent]:
                    data[model] = ""  # another agent doesn't have this model
            for key, value in patch.items():
                if key not in data or value is None:
                    continue
                if key == "backend" and value not in SUPPORTED_BACKENDS:
                    continue
                if key == "codingAgent" and value not in SUPPORTED_CODING_AGENTS:
                    continue
                if key in ("quickAgent", "screenAgent") and value not in SUPPORTED_CODING_AGENTS + ("",):
                    continue
                if key == "safetyMode" and value not in SUPPORTED_SAFETY_MODES:
                    continue
                if key == "interactionMode" and value not in SUPPORTED_INTERACTION_MODES:
                    continue
                if key == "whenInterrupted" and value not in SUPPORTED_INTERRUPTIONS:
                    continue
                if key == "planChoice" and value not in SUPPORTED_PLAN_CHOICES:
                    continue
                if key == "voiceMode" and value not in SUPPORTED_VOICE_MODES:
                    continue
                if key == "ttsEngine" and value not in SUPPORTED_TTS_ENGINES:
                    continue
                if key == "previewMode" and value not in SUPPORTED_PREVIEW_MODES:
                    continue
                if key == "screenEngine" and value not in SUPPORTED_SCREEN_ENGINES:
                    continue
                if key == "fastModel":
                    value = str(value).strip() or DojiSettings.fastModel
                if key == "companionPosition" and value not in SUPPORTED_COMPANION_POSITIONS:
                    continue
                if key in ("fastReplies", "nextMoves", "keepFiles"):
                    value = bool(value)
                if key == "privateApp":
                    value = str(value).strip()
                if key == "voiceLanguages":
                    value = language_codes(value)
                if key == "maxSteps":
                    value = max(1, min(500, int(value)))
                if key == "timeoutSeconds":
                    raw_t = int(value)
                    value = 0 if raw_t <= 0 else max(15, min(86400, raw_t))
                if key == "inactivityTimeoutSeconds":
                    raw_it = int(value)
                    value = 0 if raw_it <= 0 else max(60, min(86400, raw_it))
                if key == "ttsSpeed":
                    value = max(0.5, min(2.0, float(value)))
                if key == "apiBaseURL":
                    value = str(value).strip().rstrip("/")
                data[key] = value
            _pair_up(data)
            # Synchronize voiceMode and legacy voiceOutputEnabled
            if "voiceMode" in patch and patch["voiceMode"] in SUPPORTED_VOICE_MODES:
                data["voiceMode"] = patch["voiceMode"]
                data["voiceOutputEnabled"] = patch["voiceMode"] != "off"
            elif "voiceOutputEnabled" in patch and patch["voiceOutputEnabled"] is not None:
                enabled = bool(patch["voiceOutputEnabled"])
                data["voiceOutputEnabled"] = enabled
                if enabled and data["voiceMode"] == "off":
                    data["voiceMode"] = "actions"
                elif not enabled:
                    data["voiceMode"] = "off"
            self._settings = DojiSettings(**data)
            self._save_locked()
            return DojiSettings(**asdict(self._settings))

    def to_response_dict(self) -> dict[str, Any]:
        s = self.get()
        payload = asdict(s)
        payload["contractVersion"] = CONTRACT_VERSION
        payload["detectedCodingAgents"] = detect_coding_agents()
        return payload
