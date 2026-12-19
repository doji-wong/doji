"""Client for `codex app-server`: one long-lived Codex process spoken to over stdio.

`codex exec` starts a new process and reloads its whole setup for every request. The app server
stays up, so a request costs one model call. Messages are JSON objects, one per line:

- requests we send get a reply with the same id,
- the server sends notifications (no id) about threads and turns,
- the server also sends requests of its own, such as "run this tool"; each needs our reply.

This module only moves messages. What a turn does with them is in fast_engine.py.
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from ..branding import APP_NAME

CLIENT_INFO = {"name": APP_NAME.lower(), "title": APP_NAME, "version": "1.0"}


class AppServerError(RuntimeError):
    """The app server refused a request or went away."""

    def __init__(self, message: str, code: int | None = None, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


@dataclass
class _Pending:
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: dict[str, Any] | None = None


# Put on every thread queue when the process goes away, so nobody waits forever.
CLOSED: dict[str, Any] = {"method": "doji/closed", "params": {}}


class CodexAppServer:
    """Owns the process, matches replies to requests, and routes the rest by thread id."""

    def __init__(
        self,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
    ) -> None:
        self._command = command
        self._env = env
        self._cwd = cwd
        self._popen = popen
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, _Pending] = {}
        self._threads: dict[str, queue.Queue[dict[str, Any]]] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._stderr_tail: list[str] = []
        self._closed = False

    # -- lifecycle ------------------------------------------------------------

    def start(self, timeout: float = 15.0) -> dict[str, Any]:
        """Start the process and shake hands. Raises AppServerError when it can't."""
        try:
            self._proc = self._popen(
                self._command,
                cwd=self._cwd,
                env=self._env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
        except OSError as exc:
            raise AppServerError(f"Could not start Codex: {exc}") from exc
        threading.Thread(target=self._read_loop, name="doji-codex-read", daemon=True).start()
        threading.Thread(target=self._read_stderr, name="doji-codex-stderr", daemon=True).start()
        info = self.request(
            "initialize",
            {"clientInfo": CLIENT_INFO, "capabilities": {"experimentalApi": True}},
            timeout=timeout,
        )
        self.notify("initialized", {})
        return info

    @property
    def alive(self) -> bool:
        proc = self._proc
        return proc is not None and not self._closed and proc.poll() is None

    @property
    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_tail[-5:])

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        proc = self._proc
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except (OSError, ProcessLookupError):
                    try:
                        proc.terminate()
                    except OSError:
                        pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            except OSError:
                pass
        self._fail_everything()

    def _fail_everything(self) -> None:
        with self._lock:
            self._closed = True
            pending = list(self._pending.values())
            self._pending.clear()
            queues = list(self._threads.values())
        for p in pending:
            p.error = {"message": "Codex stopped before it answered."}
            p.done.set()
        for q in queues:
            q.put(CLOSED)

    # -- messages out ------------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or self._closed:
            raise AppServerError("Codex isn't running.")
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise AppServerError(f"Codex stopped: {exc}") from exc

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            pending = self._pending[rid] = _Pending()
        try:
            self._send({"id": rid, "method": method, "params": params or {}})
            if not pending.done.wait(timeout):
                raise AppServerError(f"Codex didn't answer {method} within {timeout:.0f} s.")
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if pending.error is not None:
            err = pending.error
            raise AppServerError(str(err.get("message") or err), code=err.get("code"), data=err.get("data"))
        return pending.result if isinstance(pending.result, dict) else {}

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"method": method, "params": params or {}})

    def reply(self, request_id: Any, result: dict[str, Any]) -> None:
        self._send({"id": request_id, "result": result})

    def reply_error(self, request_id: Any, message: str, code: int = -32000) -> None:
        self._send({"id": request_id, "error": {"code": code, "message": message}})

    # -- messages in ----------------------------------------------------------------

    def listen(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Also hand every notification to `callback` (used for account limits)."""
        self._listeners.append(callback)

    def thread_queue(self, thread_id: str) -> queue.Queue[dict[str, Any]]:
        """Notifications and server requests for one thread, in order."""
        with self._lock:
            q = self._threads.get(thread_id)
            if q is None:
                q = self._threads[thread_id] = queue.Queue()
            if self._closed:
                q.put(CLOSED)
            return q

    def drop_thread(self, thread_id: str) -> None:
        with self._lock:
            self._threads.pop(thread_id, None)

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                text = line.strip()
                if text:
                    self._stderr_tail.append(text[:400])
                    del self._stderr_tail[:-20]
        except (OSError, ValueError):
            pass

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self._dispatch(message)
        except (OSError, ValueError):
            pass
        finally:
            self._fail_everything()

    def _dispatch(self, message: dict[str, Any]) -> None:
        if "method" not in message:
            with self._lock:
                pending = self._pending.get(message.get("id"))  # type: ignore[arg-type]
            if pending is not None:
                pending.result = message.get("result")
                error = message.get("error")
                pending.error = error if isinstance(error, dict) else None
                pending.done.set()
            return
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        thread_id = str(params.get("threadId") or (params.get("thread") or {}).get("id") or "")
        if "id" in message:
            with self._lock:
                q = self._threads.get(thread_id) if thread_id else None
            if q is None:
                # Nobody is running this thread any more: don't leave the server waiting.
                try:
                    self.reply_error(message["id"], "No run is listening.")
                except AppServerError:
                    pass
                return
            q.put(message)
            return
        for callback in list(self._listeners):
            try:
                callback(message)
            except Exception:  # noqa: BLE001 - a listener must not stop the reader
                pass
        if thread_id:
            with self._lock:
                q = self._threads.get(thread_id)
            if q is not None:
                q.put(message)
