"""A tiny Wayland compositor for tests: accepts Doji's virtual mouse and keyboard and writes down
what they send. Nothing reaches the real desktop.
"""

from __future__ import annotations

import os
import re
import socket
import struct
import threading
import time
from pathlib import Path

from doji_linux.linux.virtual_keyboard import CHARACTERS, KEYS

POINTER = "zwlr_virtual_pointer_manager_v1"
KEYBOARD = "zwp_virtual_keyboard_manager_v1"


class FakeCompositor:
    def __init__(self, path: Path, interfaces: tuple[str, ...] = ("wl_seat", POINTER, KEYBOARD)) -> None:
        self.path = path
        self.interfaces = interfaces
        self.events: list[tuple[str, int, bytes]] = []  # (device, request opcode, arguments)
        self.keymaps: list[str] = []
        self.connections = 0
        self._open: list[socket.socket] = []
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(path))
        self._server.listen(4)
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            self.connections += 1
            self._open.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def hang_up(self) -> None:
        """What a compositor restart looks like to a client."""
        for conn in self._open:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()
        self._open.clear()

    def close(self) -> None:
        self.hang_up()
        self._server.close()

    def _serve(self, conn: socket.socket) -> None:
        objects = {1: "wl_display"}
        buffer, files = b"", []

        def send(obj: int, opcode: int, body: bytes) -> None:
            conn.sendall(struct.pack("=II", obj, ((8 + len(body)) << 16) | opcode) + body)

        while True:
            try:
                data, fds, _, _ = socket.recv_fds(conn, 65536, 8)
            except OSError:
                return
            if not data:
                return
            files += fds
            buffer += data
            while len(buffer) >= 8:
                obj, head = struct.unpack_from("=II", buffer)
                size, opcode = head >> 16, head & 0xFFFF
                if len(buffer) < size:
                    break
                body, buffer = buffer[8:size], buffer[size:]
                kind = objects.get(obj)
                if kind == "wl_display" and opcode == 1:
                    registry = struct.unpack("=I", body)[0]
                    objects[registry] = "wl_registry"
                    for name, interface in enumerate(self.interfaces, 1):
                        raw = interface.encode() + b"\0"
                        send(registry, 0, struct.pack("=II", name, len(raw)) + raw + b"\0" * (-len(raw) % 4) + struct.pack("=I", 1))
                elif kind == "wl_display":
                    send(struct.unpack("=I", body)[0], 0, struct.pack("=I", 1))
                elif kind == "wl_registry":
                    name, new_id = struct.unpack_from("=I", body)[0], struct.unpack_from("=I", body, len(body) - 4)[0]
                    objects[new_id] = self.interfaces[name - 1]
                elif kind in (POINTER, KEYBOARD):
                    objects[struct.unpack("=II", body)[1]] = "pointer" if kind == POINTER else "keyboard"
                elif kind == "keyboard" and opcode == 0:
                    fd = files.pop(0)
                    self.keymaps.append(os.pread(fd, 1 << 20, 0).rstrip(b"\0").decode())
                    os.close(fd)
                    self.events.append((kind, opcode, body))
                elif kind in ("pointer", "keyboard"):
                    self.events.append((kind, opcode, body))

    # -- what arrived, in words ----------------------------------------------------

    def wait_for(self, count: int, timeout: float = 2.0) -> list[tuple[str, int, bytes]]:
        deadline = time.monotonic() + timeout
        while len(self.events) < count and time.monotonic() < deadline:
            time.sleep(0.005)
        return list(self.events)

    def settle(self) -> None:
        """Wait until nothing new arrives."""
        seen = -1
        while seen != len(self.events):
            seen = len(self.events)
            time.sleep(0.03)

    def keys(self) -> list[str]:
        """Key presses the way an app would see them, such as "ctrl+l", "H", "Return"."""
        self.settle()
        names = {code: name for name, code in KEYS.items()}
        plain = {code: ch for ch, (code, shift) in CHARACTERS.items() if not shift}
        shifted = {code: ch for ch, (code, shift) in CHARACTERS.items() if shift}
        keymaps, spare, mods, out = iter(self.keymaps), {}, 0, []
        for kind, opcode, body in self.events:
            if kind != "keyboard":
                continue
            if opcode == 0:
                found = re.findall(r"<FK(\d+)>.*?\[ (.*?) \]", next(keymaps))
                spare = {183 + int(n) - 13: [chr(int(u[1:], 16)) for u in chars.split(", ")] for n, chars in found}
            elif opcode == 2:
                mods = struct.unpack("=IIII", body)[0]
            else:
                _, code, down = struct.unpack("=III", body)
                if not down or code in (42, 29, 56, 125):
                    continue
                if code in spare:
                    key = spare[code][1 if mods & 1 else 0]
                elif mods & 1 and code in shifted:
                    key = shifted[code]
                else:
                    key = names.get(code) or plain.get(code, str(code))
                held = [name for name, bit in (("ctrl", 4), ("alt", 8), ("logo", 64)) if mods & bit]
                out.append("+".join([*held, key]))
        return out

    def text(self) -> str:
        return "".join({"Return": "\n", "Tab": "\t", "space": " "}.get(k, k) for k in self.keys())
