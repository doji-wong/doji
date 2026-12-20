"""Doji's Mac app, as far as the core can tell: it answers on the other end of the line and writes down what it was told to do."""

from __future__ import annotations

import base64
import contextlib
import json
import socket
import threading
from typing import Any

from PIL import Image

from doji_linux.mac.app_line import AppLine


def window(number: int, app: str, title: str, box: tuple[int, int, int, int], place: int, **more: Any) -> dict[str, Any]:
    return {
        "address": hex(number), "stableId": str(number), "class": app, "initialClass": app, "title": title, "pid": 100 + number, "at": list(box[:2]), "size": list(box[2:]),
        "mapped": True, "visible": True, "hidden": False, "floating": True, "fullscreen": 0, "focusHistoryID": place, "onTop": -place, "focused": place == 0, **more,
    }


class FakeMacApp:
    """Two windows on a screen of 1000x600 points, with two pixels for each: green notes in front of a red bank."""

    COLORS = {1: (0, 200, 0), 2: (200, 0, 0)}

    def __init__(self) -> None:
        mine, theirs = socket.socketpair()
        self._end = mine
        self.allowed = {"control": True, "pictures": True}
        self.windows = [window(1, "Notes", "Groceries", (0, 25, 600, 500), 0), window(2, "Bank", "SECRET balance", (400, 25, 600, 500), 1)]
        self.menus: list[str] = []
        self.clipboard = "SECRET copied"
        self.selected = "SECRET selected"
        self.nodes: list[dict[str, Any]] = []
        self.element: dict[str, Any] = {}
        self.focused: dict[str, Any] = {}
        self.playing = False
        self.corrects = False  # the caret is in a text area of a Mac app
        self.no_microphone = ""  # why it doesn't open
        self.at = {"x": 10.0, "y": 10.0}
        self.done: list[dict[str, Any]] = []
        self.line = AppLine(theirs)
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        with contextlib.suppress(OSError):  # twice is fine
            self._end.shutdown(socket.SHUT_RDWR)

    def touch(self, kind: str) -> None:
        self._end.sendall(json.dumps({"event": "hands", "kind": kind}).encode() + b"\n")

    def hear(self, sound: bytes, recording: int | None = None) -> None:
        """The microphone heard this, in the recording that is on."""
        number = self.did("listen")[-1]["of"] if recording is None else recording
        self._end.sendall(json.dumps({"event": "sound", "of": number, "pcm": base64.b64encode(sound).decode()}).encode() + b"\n")

    def hear_system(self, sound: bytes, recording: int | None = None) -> None:
        """ScreenCaptureKit captured this system/app audio chunk."""
        number = self.did("watchAudio")[-1]["of"] if recording is None else recording
        self._end.sendall(json.dumps({"event": "systemSound", "of": number, "pcm": base64.b64encode(sound).decode()}).encode() + b"\n")

    def did(self, what: str) -> list[dict[str, Any]]:
        return [d for d in self.done if d["do"] == what]

    @property
    def typed(self) -> str:
        parts: list[str] = []
        for d in self.done:
            if d["do"] == "type":
                parts.append(d["text"])
            elif d["do"] == "typeBatch":
                parts.extend(d.get("pieces") or [])
        return "".join(parts)

    @property
    def keys(self) -> list[str]:
        return ["+".join([*d["with"], d["key"]]) for d in self.did("key")]

    def _serve(self) -> None:
        with self._end.makefile("rb") as lines:
            for line in lines:
                asked = json.loads(line)
                self.done.append(asked)
                if "id" not in asked:
                    continue  # only told
                try:
                    self._end.sendall(json.dumps({**self._answer(asked), "id": asked["id"]}).encode() + b"\n")
                except OSError:
                    return  # the test closed it

    def _answer(self, a: dict[str, Any]) -> dict[str, Any]:
        what = a["do"]
        if what == "allowed":
            return dict(self.allowed)
        if what == "screens":
            return {"locked": False, "screens": [{"id": 7, "name": "Screen", "x": 0, "y": 0, "width": 2000, "height": 1200, "scale": 2, "focused": True, "free": [0, 25, 1000, 575]}]}
        if what == "pointer":
            return self.at
        if what == "picture":
            return self._picture(a) if self.allowed["pictures"] else {"error": "No pictures yet."}
        if what == "clipboard":
            return {"text": self.clipboard}
        if what == "playing":
            return {"on": self.playing}
        if what == "everyWindow":
            numbers = [int(w["address"], 16) for w in self.windows]
            return {"newest": max(numbers, default=0) + 1, "windows": [
                {"number": n, "class": w["class"], "title": w["title"], "shown": w["visible"]} for n, w in zip(numbers, self.windows)]}
        if what == "listen":
            return {"error": self.no_microphone} if self.no_microphone else {"ok": True}
        if what == "watchAudio":
            return {"ok": True} if self.allowed.get("pictures", True) else {"error": "No pictures yet."}
        if what in ("watch", "copy", "keepClipboard", "returnClipboard"):
            return {"ok": True}
        if not self.allowed["control"]:
            return {"error": "No mouse yet."}
        if what == "windows":
            return {"windows": self.windows, "menus": self.menus}
        if what == "focus":
            front = next(w for w in self.windows if int(w["address"], 16) == a["window"])
            self.windows = [front, *(w for w in self.windows if w is not front)]
            for place, one in enumerate(self.windows):
                one.update(focusHistoryID=place, onTop=-place, focused=place == 0)
        if what == "place":
            next(w for w in self.windows if int(w["address"], 16) == a["window"]).update(at=[a["x"], a["y"]], size=[a["width"], a["height"]])
        if what == "move":
            self.at = {"x": a["x"], "y": a["y"]}
        if what == "insert":
            return {"ok": self.corrects}
        if what == "tree":
            return {"nodes": self.nodes, "cut": False}
        if what == "selected":
            return {"text": self.selected}
        return {"elementAt": self.element, "focused": self.focused}.get(what, {"ok": True})

    def _picture(self, a: dict[str, Any]) -> dict[str, Any]:
        size = round(a["width"] * a["scale"]), round(a["height"] * a["scale"])
        picture = Image.new("RGB", size, self.COLORS[a["window"]] if a["window"] else (0, 0, 200))
        if not a["window"]:
            for one in reversed(self.windows):
                (x, y), (w, h) = one["at"], one["size"]
                left, top = round((x - a["x"]) * a["scale"]), round((y - a["y"]) * a["scale"])
                picture.paste(self.COLORS[int(one["address"], 16)], (left, top, left + round(w * a["scale"]), top + round(h * a["scale"])))
        picture.save(a["path"], "JPEG")
        return {"ok": True}
