"""One connection to the compositor holding one virtual input device.

A small client for the Wayland wire protocol: just the few messages Doji's virtual pointer and
keyboard need. Message layout: object id (u32), size << 16 | opcode (u32), then the arguments.
Events sent this way never appear as a kernel input device, which is how Doji tells its own input
from the user's (see takeover.py).
"""

from __future__ import annotations

import os
import select
import socket
import struct
import threading
import time
from pathlib import Path

RETRY_SECONDS = 5.0


class DeviceUnavailable(RuntimeError):
    """The compositor isn't reachable or doesn't offer this kind of device."""


def wayland_socket() -> Path | None:
    name = os.environ.get("WAYLAND_DISPLAY") or ""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if name:
        path = Path(name) if name.startswith("/") else Path(runtime) / name
        return path if path.exists() else None
    found = sorted(p for p in Path(runtime).glob("wayland-*") if not p.name.endswith(".lock"))
    return found[0] if found else None


def wire_string(text: str) -> bytes:
    raw = text.encode("utf-8") + b"\0"
    return struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


class WaylandDevice:
    """Base for the virtual pointer and keyboard. Thread-safe; reconnects after a restart."""

    MANAGER = ""  # the interface that creates the device
    LABEL = "virtual device"

    def __init__(self, socket_path: Path | None = None, timeout: float = 1.0) -> None:
        self._path = socket_path
        self._timeout = timeout
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._device = 0
        self._registry = 0
        self._next_id = 1
        self._failed_at = 0.0

    def _create(self, manager: int, names: dict[str, int]) -> None:
        """Create the device from its manager and set self._device. Runs on every connection."""
        raise NotImplementedError

    # -- connection -----------------------------------------------------------

    def available(self) -> bool:
        """True when the compositor offers this device. A failure is remembered briefly."""
        with self._lock:
            if self._sock is not None:
                return True
            if self._failed_at and time.monotonic() - self._failed_at < RETRY_SECONDS:
                return False
            try:
                self._connect()
                return True
            except (DeviceUnavailable, OSError):
                self._failed_at = time.monotonic()
                self._drop()
                return False

    def close(self) -> None:
        with self._lock:
            self._drop()

    def _drop(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._device = 0

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _send(self, obj: int, opcode: int, args: bytes = b"", fds: tuple[int, ...] = ()) -> None:
        assert self._sock is not None
        message = struct.pack("=II", obj, ((8 + len(args)) << 16) | opcode) + args
        if fds:
            socket.send_fds(self._sock, [message], list(fds))
        else:
            self._sock.sendall(message)

    def _bind(self, name: int, interface: str, version: int = 1) -> int:
        obj = self._new_id()
        self._send(self._registry, 0, struct.pack("=I", name) + wire_string(interface) + struct.pack("=II", version, obj))
        return obj

    def _read_until(self, callback: int) -> list[tuple[int, int, bytes]]:
        """Every event up to the reply to a `sync` request."""
        assert self._sock is not None
        events: list[tuple[int, int, bytes]] = []
        buffer = b""
        deadline = time.monotonic() + self._timeout
        while True:
            while len(buffer) >= 8:
                obj, head = struct.unpack_from("=II", buffer)
                size, opcode = head >> 16, head & 0xFFFF
                if size < 8:
                    raise DeviceUnavailable("The compositor sent a broken message.")
                if len(buffer) < size:
                    break
                body, buffer = buffer[8:size], buffer[size:]
                if obj == 1 and opcode == 0:
                    raise DeviceUnavailable(f"The compositor rejected Doji's {self.LABEL}.")
                if obj == callback:
                    return events
                events.append((obj, opcode, body))
            left = deadline - time.monotonic()
            if left <= 0:
                raise DeviceUnavailable("The compositor didn't answer.")
            self._sock.settimeout(left)
            chunk = self._sock.recv(65536)
            if not chunk:
                raise DeviceUnavailable("The compositor closed the connection.")
            buffer += chunk

    def _sync(self) -> list[tuple[int, int, bytes]]:
        callback = self._new_id()
        self._send(1, 0, struct.pack("=I", callback))
        return self._read_until(callback)

    def _connect(self) -> None:
        path = self._path or wayland_socket()
        if path is None:
            raise DeviceUnavailable("No Wayland session was found.")
        self._next_id = 1
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        self._sock.settimeout(self._timeout)
        self._sock.connect(str(path))
        self._registry = self._new_id()
        self._send(1, 1, struct.pack("=I", self._registry))
        names: dict[str, int] = {}
        for obj, opcode, body in self._sync():
            if obj != self._registry or opcode != 0:
                continue
            name, length = struct.unpack_from("=II", body)
            names.setdefault(body[8 : 8 + max(0, length - 1)].decode("utf-8", "replace"), name)
        if self.MANAGER not in names:
            raise DeviceUnavailable(f"This compositor has no {self.LABEL} support.")
        self._create(self._bind(names[self.MANAGER], self.MANAGER), names)
        self._sync()  # raises if the compositor refused any of it
        self._failed_at = 0.0

    def _still_open(self) -> bool:
        """Drain pending events; False when the compositor has gone (restart, logout)."""
        assert self._sock is not None
        while select.select([self._sock], [], [], 0)[0]:
            self._sock.settimeout(self._timeout)
            data = self._sock.recv(65536)
            if not data:
                return False
            # wl_display.error means this connection is finished.
            if len(data) >= 8 and struct.unpack_from("=II", data)[0] == 1 and struct.unpack_from("=II", data)[1] & 0xFFFF == 0:
                return False
        return True

    def _emit(self, *requests: tuple[int, bytes]) -> None:
        """Send requests to the device, reconnecting once if the compositor restarted."""
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._sock is not None and not self._still_open():
                        self._drop()
                    if self._sock is None:
                        self._connect()
                    for opcode, args in requests:
                        self._send(self._device, opcode, args)
                    return
                except (DeviceUnavailable, OSError) as exc:
                    self._drop()
                    if attempt:
                        self._failed_at = time.monotonic()
                        raise DeviceUnavailable(str(exc)) from exc

    @staticmethod
    def _now() -> int:
        return int(time.monotonic() * 1000) & 0xFFFFFFFF
