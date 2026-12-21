"""Loopback HTTP + SSE server for Doji Linux."""

from __future__ import annotations

import hmac
import http.cookies
import json
import os
import queue
import re
import secrets
import threading
import time
import urllib.request
import uuid
from collections import deque
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import setup_check, web_panel
from .agent.automations import AutomationStore
from .agent.fast_engine import FastEngine
from .file_undo import FileKeeper
from .agent.service import AgentRouteService
from .branding import CONTRACT_VERSION, IS_MAC, REPO_ROOT, runtime_manifest_path, script_command, write_private_file
from .config import SettingsStore
from .companion import CompanionSpot, look_behind
from .cursor_hub import CursorHub
from .desktop_service import DesktopService, is_terminal
from .linux.hyprland import app_class
from .linux.permissions import probe_permissions
from .linux.takeover import TakeoverWatcher
from .linux.sounds import SoundPlayer
from .linux.stt import LANGUAGES, SpeechInput
from .linux.tts import SpeechOutput
from .models import ModelLists
from .route_catalog import API_GUIDE, bootstrap_routes, public_routes_response
from .watcher import CourseWatcher


# Doji only listens on this computer, but any web page open in a browser here could still send it
# requests. Browsers name the page in Origin, and the name they looked up in Host.
_OWN_NAMES = ("127.0.0.1", "localhost", "[::1]")
AUTH_COOKIE = "doji_session"
_AUTH_WINDOW_SECONDS = 900.0
_AUTH_MAX_FAILURES = 10


def from_this_computer(host: str | None, origin: str | None, fetch_site: str | None = None) -> bool:
    """False for a request a web page made. Doji's own control panel is served from the same address."""

    def own(address: str) -> bool:
        return re.sub(r":\d+$", "", address.strip().lower()) in _OWN_NAMES

    if fetch_site and fetch_site.strip().lower() == "cross-site":
        return False
    if host and not own(host):
        return False
    return not origin or (origin.lower().startswith("http://") and own(origin[7:]) and origin[7:].lower() == (host or "").strip().lower())


def _mac_app() -> Any:
    """The line to Doji's Mac app (mac/app_line.py): macOS lets only that see the screen, use the mouse and listen."""
    if not IS_MAC:
        return None
    from .mac import app_line

    return app_line.line()


def _eyes_and_hands(line: Any) -> dict[str, Any]:
    """What sees and uses the screen on this computer. DesktopService brings what Omarchy needs itself."""
    if line is None:
        return {}
    from .mac.elements import MacElements
    from .mac.hands import MacHands
    from .mac.pictures import MacPictures
    from .mac.windows import MacWindows

    windows = MacWindows(line)
    return {
        "hyprland": windows, "screenshots": MacPictures(line), "atspi": MacElements(line),
        "input_backend": MacHands(line, in_terminal=lambda: is_terminal(app_class(windows._active_client() or {}))),
    }


def _ears(line: Any) -> SpeechInput:
    if line is None:
        return SpeechInput()
    from .mac.microphone import MacMicrophone

    return SpeechInput(microphone=lambda: MacMicrophone(line))


class AlreadyRunning(RuntimeError):
    """Another Doji has the port. Two at once would run every automation twice."""


def answers_as_doji(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(base_url + "/health", timeout=2.0) as reply:
            return "contractVersion" in json.load(reply)
    except (OSError, ValueError):
        return False


class DojiRuntime:
    """Owns the loopback HTTP server, services, settings, and runtime manifest lifecycle."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        settings_store: SettingsStore | None = None,
        desktop_service: DesktopService | None = None,
        manifest_path: Path | None = None,
        automation_store: AutomationStore | None = None,
        fast_engine: FastEngine | None = None,
        speech_input: SpeechInput | None = None,
        watch_input: bool = False,
        api_token: str | None = None,
    ) -> None:
        self.host = host
        self.requested_port = port
        self.api_token: str = api_token if api_token else secrets.token_urlsafe(32)
        self._auth_lock = threading.Lock()
        self._auth_failures: deque[float] = deque()
        self.settings_store = settings_store or SettingsStore()
        app = _mac_app()
        self.sound_player = SoundPlayer(
            enabled_provider=lambda: self.settings_store.get().soundEffectsEnabled,
            through=(lambda path: app.tell("sound", path=str(path))) if app is not None else None,
        )
        self.speech_output = SpeechOutput()
        self.cursor_hub = (
            desktop_service.cursor
            if desktop_service
            else CursorHub(
                sound_player=self.sound_player,
                speech_output=self.speech_output,
                speech_settings_provider=self.settings_store.get,
            )
        )
        self.desktop = desktop_service or DesktopService(
            **_eyes_and_hands(app),
            cursor_hub=self.cursor_hub,
            interaction_mode_provider=lambda: self.settings_store.get().interactionMode,
        )
        self.agent = AgentRouteService(
            desktop=self.desktop,
            settings_store=self.settings_store,
            base_url_provider=lambda: self.base_url,
            speech_output=self.speech_output,
            automation_store=automation_store,
            fast_engine=fast_engine,
            # Only the real daemon copies the user's files before a job, and looks at their plans by itself.
            files=FileKeeper() if watch_input else None,
            reads_plans=watch_input,
        )
        self.speech_input = speech_input or _ears(app)
        self.speech_input.connect(
            self._voice_event, languages=lambda: self.settings_store.get().voiceLanguages, before=self.speech_output.stop
        )
        mac_audio_factory = None
        if IS_MAC and app is not None:
            from .mac.audio import MacSystemAudio

            def _open_mac_audio(win: dict[str, Any] | None = None) -> MacSystemAudio:
                pid = int((win or {}).get("pid") or 0) or None
                return MacSystemAudio(app, pid=pid)

            mac_audio_factory = _open_mac_audio

        self.watcher = CourseWatcher(
            desktop=self.desktop,
            transcribe=self.speech_input.transcribe_pcm if self.speech_input.installed() else None,
            audio_stream_factory=mac_audio_factory,
            synthesize=self._synthesize_watch_notes if watch_input else None,
            emit=self.cursor_hub.emit,
        )
        self.agent.watcher = self.watcher
        self.speech_output.languages = self.speech_input.languages
        self.cursor_hub.run_state = self.agent.gate.snapshot
        self.agent.gate.listen(lambda event: self.cursor_hub.emit("run_state", **event))
        self.companion = CompanionSpot(self.cursor_hub.emit)
        if getattr(self.desktop, "input", None) is not None:
            self.desktop.input.make_way = self.companion.make_way
        # Only the real daemon starts agents to ask for their models.
        self.models = ModelLists(lambda: self.cursor_hub.emit("settings"), **({} if watch_input else {"ask": lambda _agent: []}))
        # Only the real daemon watches the user's mouse and keyboard, and only while a run is on.
        self.takeover = self._input_watcher() if watch_input else None
        self.manifest_path = manifest_path or runtime_manifest_path()
        self.loaded = time.time()
        self.started_at: str | None = None
        self.base_url: str | None = None
        self.ask_keepalive_seconds: float = 15.0
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_token}"}

    def check_token(self, candidate: str) -> bool:
        return bool(candidate) and hmac.compare_digest(candidate, self.api_token)

    def _auth_rate_limited(self) -> bool:
        now = time.monotonic()
        with self._auth_lock:
            while self._auth_failures and now - self._auth_failures[0] > _AUTH_WINDOW_SECONDS:
                self._auth_failures.popleft()
            return len(self._auth_failures) >= _AUTH_MAX_FAILURES

    def _record_auth_failure(self) -> None:
        now = time.monotonic()
        with self._auth_lock:
            while self._auth_failures and now - self._auth_failures[0] > _AUTH_WINDOW_SECONDS:
                self._auth_failures.popleft()
            self._auth_failures.append(now)

    def _input_watcher(self) -> Any:
        def pointer() -> tuple[float, float] | None:
            spot = self.desktop.hyprland.cursor_position()
            return (spot["x"], spot["y"]) if spot.get("x") or spot.get("y") else None

        gate = self.agent.gate
        if IS_MAC:
            from .mac import app_line
            from .mac.hands import MacTakeover

            watcher: Any = MacTakeover(app_line.line(), gate.user_input, lambda: self.agent.cancel())
        else:
            watcher = TakeoverWatcher(
                gate.user_input, lambda: self.agent.cancel(), pointer=pointer, moved_by_doji=lambda: self.desktop.input.moves
            )
        gate.on_busy = lambda busy: watcher.start() if busy else watcher.stop()
        return watcher

    def _voice_event(self, kind: str, **fields: Any) -> None:
        if fields.get("state") == "words":  # "yes" to an open question, or "stop", rather than a new request
            fields["means"] = self.agent.meaning_of(str(fields.get("text") or ""))
        self.cursor_hub.emit(kind, **fields)

    def listen(self, action: str) -> dict[str, Any]:
        """Hold to talk: the talk key (press, release), the microphone button (handsFree), Enter (finish), Esc (cancel)."""
        ears = self.speech_input
        starts = {"press": ears.press, "handsFree": lambda: ears.start(hands_free=True)}
        ends = {"release": ears.release, "finish": ears.finish, "cancel": ears.cancel}
        if action in starts:
            # Nobody should be recorded without seeing it.
            seen = self.cursor_hub.shell_loaded is not None
            ok, words = starts[action]() if seen else (False, "Doji can't show that it is listening." + ("" if IS_MAC else " Run omarchy-restart-shell."))
            if not ok:
                self.cursor_hub.emit("voice", state="failed", text=words)
        elif action in ends:
            ok = ends[action]()
            words = "Done." if ok else "Doji isn't listening."
        else:
            raise ValueError("action must be press, release, handsFree, finish or cancel.")
        return {"contractVersion": CONTRACT_VERSION, "ok": ok, "listening": ears.listening, "summary": words}

    def cancel(self, run_id: str | None) -> dict[str, Any]:
        """Stop one run, or everything Doji is doing, listening included."""
        heard = self.speech_input.cancel() if run_id is None else False
        stopped = self.agent.cancel(run_id)
        return {**stopped, "cancelled": True, "summary": "Stopped."} if heard else stopped

    def settings_payload(self) -> dict[str, Any]:
        return {
            **self.settings_store.to_response_dict(), "ttsStatus": self.speech_output.status(), "sttStatus": self.speech_input.status(),
            "languageNames": [{"value": code, "label": name} for code, name in LANGUAGES.items()], "openApps": self._open_apps(),
            "models": self.models.all(),
        }

    def _open_apps(self) -> list[dict[str, str]]:
        try:
            return self.desktop.privacy.open_apps()
        except Exception:  # noqa: BLE001 - the settings must open without them too
            return []

    @staticmethod
    def _allowed() -> dict[str, Any]:
        """What macOS lets Doji's app do, and a sentence when there is no app to ask."""
        from .mac.app_line import AppError, line

        try:
            return line().ask("allowed")
        except AppError as exc:
            return {"why": str(exc)}

    def setup(self) -> dict[str, Any]:
        """What Doji needs, whether it is there, and what fixes it when it isn't."""
        settings = self.settings_store.get()
        if IS_MAC:
            allowed = self._allowed()
            found = setup_check.report([
                *setup_check.check_mac(allowed),
                *setup_check.check_agents(settings),
                *setup_check.check_voice(settings, self.speech_input.status(), self.speech_output.status(), setup_check.MAC_KEYS, closed=allowed.get("microphone") is False),
                setup_check.check_running_mac(REPO_ROOT, self.loaded),
            ])
            return {**found, "mcp": script_command("register_mcp.sh")}
        binds = setup_check.hyprland_binds()
        found = setup_check.report([
            *setup_check.check_desktop(self.desktop.input, self.takeover.sees() if self.takeover else set()),
            *setup_check.check_agents(settings),
            setup_check.check_hotkeys(binds, setup_check.hyprland_config()),
            *setup_check.check_voice(settings, self.speech_input.status(), self.speech_output.status(), setup_check.hotkeys(binds)),
            setup_check.check_running(REPO_ROOT, self.loaded, self.cursor_hub.shell_loaded),
        ])
        return {**found, "mcp": script_command("register_mcp.sh")}  # lets another agent use Doji's tools

    def start(self, write_manifest: bool = True) -> str:
        runtime = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, payload: dict[str, Any], status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for name, value in (extra_headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def _send_page(self, data: bytes, content_type: str) -> None:
                self.send_response(200)
                for name, value in {"Content-Type": content_type, "Content-Length": str(len(data)), **web_panel.HEADERS}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(min(length, 2_000_000))
                if not raw.strip():
                    return {}
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}

            def _error(
                self,
                code: str,
                message: str,
                status: int = 400,
                recovery: list[str] | None = None,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self._send_json(
                    {
                        "contractVersion": CONTRACT_VERSION,
                        "ok": False,
                        "error": code,
                        "message": message,
                        "requestID": str(uuid.uuid4()),
                        "recovery": recovery or [],
                    },
                    status=status,
                    extra_headers=extra_headers,
                )

            def _refuse_web_pages(self) -> bool:
                if from_this_computer(self.headers.get("Host"), self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site")):
                    return False
                self.close_connection = True
                self._error("forbidden", "Web pages can't use Doji.", status=403)
                return True

            def _token_from_request(self) -> str:
                auth = str(self.headers.get("Authorization") or "").strip()
                if auth.lower().startswith("bearer "):
                    return auth[7:].strip()
                raw_cookie = str(self.headers.get("Cookie") or "")
                if raw_cookie:
                    jar = http.cookies.SimpleCookie()
                    try:
                        jar.load(raw_cookie)
                    except http.cookies.CookieError:
                        return ""
                    morsel = jar.get(AUTH_COOKIE)
                    if morsel is not None:
                        return str(morsel.value or "").strip()
                return ""

            def _require_auth(self) -> bool:
                if runtime.check_token(self._token_from_request()):
                    return False
                self._error(
                    "unauthorized",
                    "Doji requires its local key.",
                    status=401,
                    extra_headers={"WWW-Authenticate": "Bearer"},
                )
                return True

            def do_GET(self) -> None:  # noqa: N802
                if self._refuse_web_pages():
                    return
                path = self.path.split("?", 1)[0]
                page = web_panel.page_file(path)
                if page is not None:
                    self._send_page(*page)
                    return
                if path == "/health":
                    self._send_json(
                        {
                            "ok": True,
                            "contractVersion": CONTRACT_VERSION,
                            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        }
                    )
                    return
                if self._require_auth():
                    return
                if path == "/v1/bootstrap":
                    perms, instructions = probe_permissions(runtime.base_url, runtime.desktop.input)
                    self._send_json(
                        {
                            "contractVersion": CONTRACT_VERSION,
                            "baseURL": runtime.base_url,
                            "startedAt": runtime.started_at,
                            "permissions": perms,
                            "instructions": instructions,
                            "guide": API_GUIDE,
                            "routes": bootstrap_routes(runtime.base_url or ""),
                        }
                    )
                    return
                if path == "/v1/routes":
                    self._send_json(public_routes_response())
                    return
                if path == "/v1/setup":
                    self._send_json(runtime.setup())
                    return
                if path == "/v1/agent/availability":
                    self._send_json(runtime.agent.availability())
                    return
                if path == "/v1/agent/settings":
                    self._send_json(runtime.settings_payload())
                    return
                if path == "/v1/voice/status":
                    self._send_json(
                        {"contractVersion": CONTRACT_VERSION, **runtime.speech_output.status(), "listening": runtime.speech_input.status()}
                    )
                    return
                if path == "/v1/watch/status":
                    self._send_json(runtime.watcher.status())
                    return
                if path == "/v1/agent/sessions":
                    self._send_json(runtime.agent.sessions())
                    return
                if path == "/v1/agent/state":
                    self._send_json(runtime.agent.state())
                    return
                if path == "/v1/agent/usage":
                    self._send_json(runtime.agent.usage())
                    return
                if path == "/v1/agent/automations":
                    self._send_json(runtime.agent.list_automations())
                    return
                if path == "/v1/agent/plans":
                    self._send_json(runtime.agent.pending_plans())
                    return
                if path == "/v1/agent/actions":
                    self._send_json(runtime.agent.action_history())
                    return
                if path == "/v1/agent/skills":
                    self._send_json(runtime.agent.list_skills())
                    return
                if path == "/v1/cursor/events":
                    self._handle_cursor_sse()
                    return
                self._error("route_not_found", f"No route matched GET {path}.", status=404)

            def _shell_loaded(self) -> float | None:
                """Doji's part of the Omarchy shell says since when it runs; nobody else does."""
                try:
                    return float(parse_qs(urlsplit(self.path).query)["loaded"][0])
                except (KeyError, ValueError):
                    return None

            def _handle_cursor_sse(self) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                sub = runtime.cursor_hub.subscribe(self._shell_loaded())
                try:
                    while True:
                        try:
                            event = sub.get(timeout=15.0)
                            self.wfile.write(CursorHub.format_sse(event))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    runtime.cursor_hub.unsubscribe(sub)

            def do_POST(self) -> None:  # noqa: N802
                if self._refuse_web_pages():
                    return
                path = self.path.split("?", 1)[0]
                try:
                    body = self._read_json()
                except Exception as exc:
                    self._error("invalid_json", f"Invalid JSON request body: {exc}", status=400)
                    return

                if path == "/v1/auth/session":
                    if runtime._auth_rate_limited():
                        self._error("rate_limited", "Too many failed key attempts. Wait a few minutes and try again.", status=429)
                        return
                    candidate = str(body.get("token") or "").strip()
                    if not runtime.check_token(candidate):
                        runtime._record_auth_failure()
                        self._error("unauthorized", "That key doesn't match Doji's local key.", status=401)
                        return
                    self._send_json(
                        {"contractVersion": CONTRACT_VERSION, "ok": True},
                        extra_headers={"Set-Cookie": f"{AUTH_COOKIE}={runtime.api_token}; HttpOnly; SameSite=Strict; Path=/"},
                    )
                    return
                if path == "/v1/auth/logout":
                    self._send_json(
                        {"contractVersion": CONTRACT_VERSION, "ok": True},
                        extra_headers={"Set-Cookie": f"{AUTH_COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"},
                    )
                    return
                if self._require_auth():
                    return

                try:
                    if path == "/v1/agent/settings":
                        runtime.agent.update_settings(body)
                        self._send_json(runtime.settings_payload())
                        return
                    if path == "/v1/voice/listen":
                        action = str(body.get("action") or "")
                        if action in ("press", "handsFree"):
                            runtime.agent.warm()
                        self._send_json(runtime.listen(action))
                        return
                    if path == "/v1/voice/test":
                        s = runtime.settings_store.get()
                        sample = str(body.get("text") or "Hi, I'm Doji. This is how I sound.").strip()
                        engine = str(body.get("engine") or s.ttsEngine or "auto")
                        voice = str(body.get("voice") or s.ttsVoice or "auto")
                        speed = float(body.get("speed") or s.ttsSpeed or 1.0)
                        spoke = runtime.speech_output.speak(
                            sample,
                            engine=engine,
                            voice=voice,
                            speed=speed,
                            is_action=False,
                        )
                        st = runtime.speech_output.status()
                        self._send_json(
                            {
                                "contractVersion": CONTRACT_VERSION,
                                "ok": spoke,
                                "spoken": sample if spoke else "",
                                "status": st,
                                "summary": "Playing voice sample." if spoke else (st.get("setupHint") or "No TTS engine ready."),
                            }
                        )
                        return
                    if path == "/v1/voice/stop":
                        runtime.speech_output.stop()
                        self._send_json({"contractVersion": CONTRACT_VERSION, "ok": True, "summary": "Stopped voice output."})
                        return
                    if path == "/v1/watch/status":
                        opts = body if isinstance(body, dict) else {}
                        max_chars = int(opts.get("maxChars") or 4000)
                        self._send_json({**runtime.watcher.status(), "liveContext": runtime.watcher.live_context(max_chars=max_chars)})
                        return
                    if path == "/v1/watch/start":
                        opts = body if isinstance(body, dict) else {}
                        self._send_json(
                            runtime.watcher.start(
                                window=str(opts.get("window") or "") or None,
                                output_path=str(opts.get("outputPath") or "") or None,
                                title=str(opts.get("title") or "") or None,
                                slides_only=bool(opts.get("slidesOnly", False)),
                            )
                        )
                        return
                    if path == "/v1/watch/stop":
                        self._send_json(runtime.watcher.stop())
                        return
                    if path == "/v1/agent/run":
                        self._send_json(runtime.agent.run(body))
                        return
                    if path == "/v1/agent/ask":
                        self._handle_agent_ask_sse(body)
                        return
                    if path == "/v1/agent/pause":
                        self._send_json(runtime.agent.pause())
                        return
                    if path == "/v1/agent/resume":
                        self._send_json(runtime.agent.resume())
                        return
                    if path == "/v1/agent/next":
                        self._send_json(runtime.agent.next_step())
                        return
                    if path == "/v1/agent/answer":
                        self._send_json(runtime.agent.answer(body.get("yes") is True, str(body.get("id") or "")))
                        return
                    if path == "/v1/ask_user":
                        self._send_json(runtime.agent.ask_user(str(body.get("question") or ""), str(body.get("detail") or "")))
                        return
                    if path == "/v1/check_command":
                        self._send_json(runtime.agent.guard.review_command(str(body.get("command") or ""), body.get("folder") or None))
                        return
                    if path == "/v1/agent/hold":
                        self._send_json(runtime.agent.hold(bool(body.get("on")) if isinstance(body, dict) else False))
                        return
                    if path == "/v1/companion":
                        spot = body if isinstance(body, dict) else {}
                        runtime.companion.place(spot.get("boxes"), bool(spot.get("aside")))
                        answer = {"contractVersion": CONTRACT_VERSION, "ok": True, "summary": "Noted."}
                        if spot.get("behind"):
                            answer["behind"] = look_behind(spot.get("boxes"), spot["behind"])
                        self._send_json(answer)
                        return
                    if path == "/v1/agent/cancel":
                        self._send_json(runtime.cancel(str(body.get("runId") or "") or None))
                        return
                    if path == "/v1/agent/warm":
                        self._send_json(runtime.agent.warm())
                        return
                    if path == "/v1/agent/sessions/reset":
                        self._send_json(runtime.agent.reset_sessions())
                        return
                    if path == "/v1/agent/usage/refresh":
                        self._send_json(runtime.agent.refresh_usage())
                        return
                    if path == "/v1/agent/usage/reset":
                        self._send_json(runtime.agent.reset_usage())
                        return
                    if path == "/v1/agent/skills/clear":
                        self._send_json(runtime.agent.clear_skills())
                        return
                    if path == "/v1/agent/plans/run":
                        self._send_json(runtime.agent.run_plan(str(body.get("planId") or "") or None))
                        return
                    if path == "/v1/agent/plans/cancel":
                        self._send_json(runtime.agent.cancel_plan(str(body.get("planId") or "") or None))
                        return
                    if path == "/v1/agent/actions/undo":
                        self._send_json(runtime.agent.undo(str(body.get("groupId") or "") or None))
                        return
                    if path == "/v1/agent/actions/clear":
                        self._send_json(runtime.agent.clear_action_history())
                        return
                    if path == "/v1/context/capture":
                        self._send_json(runtime.agent.capture_context(body if isinstance(body, dict) else {}))
                        return
                    if path == "/v1/context/drop_selection":
                        self._send_json(runtime.agent.drop_context_selection(str(body.get("id") or "")))
                        return
                    if path == "/v1/agent/automations/create":
                        self._send_json(runtime.agent.create_automation(body if isinstance(body, dict) else {}))
                        return
                    if path == "/v1/agent/automations/delete":
                        self._send_json(runtime.agent.delete_automation(str(body.get("id") or "")))
                        return
                    if path == "/v1/agent/automations/toggle":
                        enabled = body.get("enabled")
                        self._send_json(runtime.agent.toggle_automation(str(body.get("id") or ""), None if enabled is None else bool(enabled)))
                        return
                    if path == "/v1/agent/automations/agent":
                        self._send_json(runtime.agent.allow_agent(str(body.get("id") or ""), body.get("allowed") is True))
                        return
                    if path == "/v1/agent/automations/run":
                        self._send_json(runtime.agent.run_automation_now(str(body.get("id") or "")))
                        return
                    if path == "/v1/agent/automations/idle":
                        try:
                            idle_seconds = float(body.get("idleSeconds") or 0.0)
                        except (TypeError, ValueError):
                            idle_seconds = 0.0
                        self._send_json(runtime.agent.report_idle(bool(body.get("idle")), idle_seconds))
                        return
                    if path == "/v1/agent/automations/pause":
                        paused = body.get("paused")
                        self._send_json(runtime.agent.pause_automations(None if paused is None else bool(paused)))
                        return
                    if path == "/v1/agent/skills/create":
                        self._send_json(runtime.agent.create_skill(str(body.get("trigger") or ""), body.get("steps") or []))
                        return
                    if path == "/v1/agent/skills/update":
                        self._send_json(runtime.agent.update_skill(str(body.get("id") or ""), body if isinstance(body, dict) else {}))
                        return
                    if path == "/v1/agent/skills/run":
                        self._send_json(runtime.agent.run_skill(str(body.get("id") or ""), preview=bool(body.get("preview"))))
                        return
                    if path == "/v1/agent/skills/export":
                        ids = body.get("ids") if isinstance(body.get("ids"), list) else None
                        self._send_json(runtime.agent.export_skills(str(body.get("path") or "") or None, ids))
                        return
                    if path == "/v1/agent/skills/import":
                        self._send_json(runtime.agent.import_skills(body if isinstance(body, dict) else {}))
                        return
                    if path == "/v1/agent/skills/delete":
                        self._send_json(runtime.agent.delete_skill(str(body.get("id") or "")))
                        return
                    if path == "/v1/list_apps":
                        self._send_json(runtime.desktop.list_apps())
                        return
                    if path == "/v1/list_windows":
                        self._send_json(runtime.desktop.list_windows(str(body.get("app") or "")))
                        return
                    if path == "/v1/open_app":
                        self._send_json(runtime.desktop.open_app(str(body.get("app") or "")))
                        return
                    if path == "/v1/observe_desktop":
                        self._send_json(
                            runtime.desktop.observe_desktop(
                                selected_window=body.get("selectedWindow"),
                                max_nodes=int(body.get("maxNodes") or 500),
                                image_mode=str(body.get("imageMode") or "path"),
                            )
                        )
                        return
                    if path == "/v1/get_window_state":
                        self._send_json(
                            runtime.desktop.get_window_state(
                                window_ref=str(body.get("window") or ""),
                                max_nodes=int(body.get("maxNodes") or 650),
                                image_mode=str(body.get("imageMode") or "path"),
                            )
                        )
                        return
                    if path == "/v1/highlight_window":
                        self._send_json(
                            runtime.desktop.highlight_window(
                                window_ref=str(body.get("window") or ""),
                                cursor=body.get("cursor"),
                                hold_seconds=float(body.get("holdSeconds") or 1.2),
                            )
                        )
                        return
                    if path == "/v1/point_at":
                        self._send_json(
                            runtime.desktop.point_at(
                                str(body.get("text") or ""),
                                window_ref=str(body.get("window") or ""),
                                element_index=body.get("elementIndex"),
                                x=body.get("x"),
                                y=body.get("y"),
                                width=body.get("width"),
                                height=body.get("height"),
                                wait=body.get("wait") is not False,
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/your_turn":
                        self._send_json(
                            runtime.desktop.your_turn(
                                str(body.get("text") or ""),
                                clicks=int(body.get("clicks") or 2),
                                window_ref=str(body.get("window") or ""),
                                x=body.get("x"),
                                y=body.get("y"),
                                width=body.get("width"),
                                height=body.get("height"),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/fetch_window":
                        self._send_json(
                            runtime.desktop.fetch_window(
                                window_ref=str(body.get("window") or ""),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/click":
                        self._send_json(
                            runtime.desktop.click(
                                window_ref=str(body.get("window") or ""),
                                element_index=body.get("elementIndex"),
                                x=body.get("x"),
                                y=body.get("y"),
                                click_count=int(body.get("clickCount") or (2 if body.get("mode") == "double" else 1)),
                                mouse_button=str(body.get("mouseButton") or "left"),
                                cursor=body.get("cursor"),
                                image_mode=str(body.get("imageMode") or "omit"),
                            )
                        )
                        return
                    if path == "/v1/scroll":
                        self._send_json(
                            runtime.desktop.scroll(
                                window_ref=str(body.get("window") or ""),
                                direction=str(body.get("direction") or "down"),
                                pages=int(body.get("pages") or 1),
                                element_index=body.get("elementIndex"),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/perform_secondary_action":
                        self._send_json(
                            runtime.desktop.perform_secondary_action(
                                window_ref=str(body.get("window") or ""),
                                element_index=int(body.get("elementIndex") or 0),
                                action=str(body.get("action") or ""),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/move_mouse":
                        self._send_json(
                            runtime.desktop.move_mouse(
                                window_ref=body.get("window"),
                                x=body.get("x"),
                                y=body.get("y"),
                                element_index=body.get("elementIndex"),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/pointer_drag":
                        self._send_json(
                            runtime.desktop.pointer_drag(
                                window_ref=body.get("window"),
                                from_x=body.get("fromX"),
                                from_y=body.get("fromY"),
                                to_x=body.get("toX"),
                                to_y=body.get("toY"),
                                from_element_index=body.get("fromElementIndex"),
                                to_element_index=body.get("toElementIndex"),
                                mouse_button=str(body.get("mouseButton") or "left"),
                                duration_ms=int(body.get("durationMs") or 340),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/mouse_down":
                        self._send_json(
                            runtime.desktop.mouse_down(
                                window_ref=body.get("window"),
                                x=body.get("x"),
                                y=body.get("y"),
                                element_index=body.get("elementIndex"),
                                mouse_button=str(body.get("mouseButton") or "left"),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/mouse_up":
                        self._send_json(
                            runtime.desktop.mouse_up(
                                window_ref=body.get("window"),
                                x=body.get("x"),
                                y=body.get("y"),
                                mouse_button=str(body.get("mouseButton") or "left"),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/wait":
                        self._send_json(
                            runtime.desktop.wait(
                                seconds=float(body.get("seconds") if body.get("seconds") is not None else 1.0),
                            )
                        )
                        return
                    if path == "/v1/drag":
                        self._send_json(
                            runtime.desktop.drag_window(
                                window_ref=str(body.get("window") or ""),
                                to_x=float(body.get("toX") or 0),
                                to_y=float(body.get("toY") or 0),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/resize":
                        self._send_json(
                            runtime.desktop.resize_window(
                                window_ref=str(body.get("window") or ""),
                                handle=str(body.get("handle") or "bottomRight"),
                                to_x=float(body.get("toX") or 800),
                                to_y=float(body.get("toY") or 600),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/set_window_frame":
                        self._send_json(
                            runtime.desktop.set_window_frame(
                                window_ref=str(body.get("window") or ""),
                                x=float(body.get("x") or 0),
                                y=float(body.get("y") or 0),
                                width=float(body.get("width") or 800),
                                height=float(body.get("height") or 600),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/type_text":
                        self._send_json(
                            runtime.desktop.type_text(
                                window_ref=str(body.get("window") or ""),
                                text=str(body.get("text") or ""),
                                element_index=body.get("elementIndex"),
                                focus_assist_mode=body.get("focusAssistMode"),
                                cursor=body.get("cursor"),
                                submit=bool(body.get("submit", False)),
                            )
                        )
                        return
                    if path == "/v1/press_key":
                        self._send_json(
                            runtime.desktop.press_key(
                                window_ref=str(body.get("window") or ""),
                                key=str(body.get("key") or ""),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/set_value":
                        self._send_json(
                            runtime.desktop.set_value(
                                window_ref=str(body.get("window") or ""),
                                element_index=int(body.get("elementIndex") or 0),
                                value=str(body.get("value") or ""),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/music_control":
                        self._send_json(
                            runtime.desktop.music_control(
                                action=str(body.get("action") or "playPause"),
                                app_hint=body.get("appHint"),
                            )
                        )
                        return
                    if path == "/v1/open_url":
                        self._send_json(
                            runtime.desktop.open_url(
                                url=str(body.get("url") or ""),
                                browser=body.get("browser"),
                                cursor=body.get("cursor"),
                                new_tab=bool(body.get("newTab", True)),
                            )
                        )
                        return
                    if path == "/v1/search_web":
                        self._send_json(
                            runtime.desktop.search_web(
                                query=str(body.get("query") or ""),
                                browser=body.get("browser"),
                                cursor=body.get("cursor"),
                                new_tab=bool(body.get("newTab", True)),
                            )
                        )
                        return
                    if path == "/v1/search_site":
                        self._send_json(
                            runtime.desktop.search_site(
                                site=str(body.get("site") or "YouTube"),
                                query=str(body.get("query") or ""),
                                browser=body.get("browser"),
                                cursor=body.get("cursor"),
                                new_tab=bool(body.get("newTab", True)),
                            )
                        )
                        return
                    if path == "/v1/play_youtube":
                        self._send_json(
                            runtime.desktop.play_youtube(
                                query=str(body.get("query") or ""),
                                browser=body.get("browser"),
                                cursor=body.get("cursor"),
                                new_tab=bool(body.get("newTab", True)),
                            )
                        )
                        return
                    if path == "/v1/omarchy_action":
                        self._send_json(
                            runtime.desktop.trigger_omarchy_action(
                                action=str(body.get("action") or ""),
                            )
                        )
                        return
                    if path == "/v1/clear_and_type":
                        self._send_json(
                            runtime.desktop.clear_and_type(
                                window_ref=str(body.get("window") or ""),
                                text=str(body.get("text") or ""),
                                element_index=body.get("elementIndex"),
                                submit=bool(body.get("submit", False)),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/find_in_app":
                        self._send_json(
                            runtime.desktop.find_in_app(
                                window_ref=str(body.get("window") or ""),
                                query=str(body.get("query") or ""),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/type_in_terminal":
                        self._send_json(
                            runtime.desktop.type_in_terminal(
                                text=str(body.get("text") or ""),
                                submit=bool(body.get("submit", False)),
                                cursor=body.get("cursor"),
                            )
                        )
                        return

                    if path == "/v1/close_window":
                        self._send_json(runtime.desktop.close_window(str(body.get("window") or ""), cursor=body.get("cursor")))
                        return
                    if path == "/v1/toggle_fullscreen":
                        self._send_json(
                            runtime.desktop.toggle_fullscreen(
                                str(body.get("window") or ""),
                                mode=str(body.get("mode") or "maximized"),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/switch_workspace":
                        self._send_json(runtime.desktop.switch_workspace(str(body.get("workspace") or "")))
                        return
                    if path == "/v1/move_to_workspace":
                        self._send_json(
                            runtime.desktop.move_to_workspace(
                                str(body.get("window") or ""),
                                str(body.get("workspace") or ""),
                                follow=bool(body.get("follow", False)),
                                cursor=body.get("cursor"),
                            )
                        )
                        return
                    if path == "/v1/get_clipboard":
                        self._send_json(runtime.desktop.get_clipboard())
                        return
                    if path == "/v1/set_clipboard":
                        self._send_json(runtime.desktop.set_clipboard(str(body.get("text") or "")))
                        return
                    if path == "/v1/volume_control":
                        self._send_json(
                            runtime.desktop.volume_control(
                                action=str(body.get("action") or "get"),
                                amount=int(body.get("amount") or 5),
                            )
                        )
                        return
                    if path == "/v1/screenshot_screen":
                        self._send_json(
                            runtime.desktop.screenshot_screen(
                                monitor=body.get("monitor"),
                                image_mode=str(body.get("imageMode") or "path"),
                            )
                        )
                        return

                    self._error("route_not_found", f"No route matched POST {path}.", status=404)
                except KeyError as exc:
                    self._error("target_not_found", str(exc).strip("'"), status=404)
                except ValueError as exc:
                    self._error("invalid_request", str(exc), status=400)
                except Exception as exc:
                    self._error("internal_error", str(exc), status=500)

            def _handle_agent_ask_sse(self, body: dict[str, Any]) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                # The stream has no length, so end it by closing the connection after 'done';
                # with HTTP/1.1 keep-alive clients would otherwise wait forever.
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()

                write_lock = threading.Lock()
                stop_keepalive = threading.Event()

                def _write_raw(raw: bytes) -> bool:
                    with write_lock:
                        try:
                            self.wfile.write(raw)
                            self.wfile.flush()
                            return True
                        except Exception:
                            return False

                def _send_frame(payload: dict[str, Any]) -> None:
                    frame = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                    _write_raw(frame)

                def _keepalive_loop() -> None:
                    interval = max(0.05, float(runtime.ask_keepalive_seconds))
                    while not stop_keepalive.wait(interval):
                        if not _write_raw(b": keepalive\n\n"):
                            return

                hb = threading.Thread(target=_keepalive_loop, daemon=True)
                hb.start()
                try:
                    # Tell the UI up front which tier this request will run as.
                    _send_frame({"type": "start", "tier": runtime.agent.predict_tier(body)})
                    result = runtime.agent.run(body, on_delta=lambda text: _send_frame({"type": "delta", "text": text}))
                    _send_frame({"type": "done", "result": result})
                finally:
                    stop_keepalive.set()

        try:
            self._httpd = ThreadingHTTPServer((self.host, self.requested_port), Handler)
        except OSError:
            if not self.requested_port:
                raise
            taken = f"http://{self.host}:{self.requested_port}"
            if answers_as_doji(taken):
                raise AlreadyRunning(f"Doji is already running at {taken}") from None
            # The fixed port is taken by another app: take any free port instead.
            self._httpd = ThreadingHTTPServer((self.host, 0), Handler)
        self._httpd.daemon_threads = True
        actual_port = int(self._httpd.server_address[1])
        self.base_url = f"http://{self.host}:{actual_port}"
        self.started_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        if write_manifest:
            self._write_manifest()

        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.base_url

    def _write_manifest(self) -> None:
        perms, instructions = probe_permissions(self.base_url, self.desktop.input)
        manifest = {
            "contractVersion": CONTRACT_VERSION,
            "baseURL": self.base_url,
            "token": self.api_token,
            "startedAt": self.started_at,
            "pid": os.getpid(),
            "permissions": perms,
            "instructions": instructions,
            "guide": API_GUIDE,
            "routes": bootstrap_routes(self.base_url or ""),
        }
        write_private_file(self.manifest_path, json.dumps(manifest, indent=2) + "\n")
        # Written as 0600 files so shell scripts and curl never put the key on the command line (ps aux).
        write_private_file(self.manifest_path.with_name("curl-auth"), f'header = "Authorization: Bearer {self.api_token}"\n')
        write_private_file(self.manifest_path.with_name("api-token"), f"{self.api_token}\n")

    def _synthesize_watch_notes(self, prompt: str, _session: Any) -> str | None:
        """Synthesize clean takeaways-only Markdown directly on the text-only answer tier (no desktop snapshot, immune to RunGate stop)."""
        try:
            reply = self.agent._coding.run(
                prompt,
                self.settings_store.get(),
                tier_override="answer",
                text_only=True,
            )
            if reply.get("ok") and reply.get("summary"):
                return str(reply["summary"])
        except Exception:  # noqa: BLE001 - fall back to concise highlights
            return None
        return None

    def stop(self) -> None:
        self.watcher.close()
        self.agent.automations.stop()
        self.agent.cancel()
        self.agent.close()
        self.speech_input.close()
        self.speech_output.close()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        try:
            if self.manifest_path.exists():
                data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if data.get("pid") == os.getpid():
                    self.manifest_path.unlink(missing_ok=True)
                    self.manifest_path.with_name("curl-auth").unlink(missing_ok=True)
                    self.manifest_path.with_name("api-token").unlink(missing_ok=True)
        except Exception:
            pass
