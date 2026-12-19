"""Screen context for "ask about this": what was on screen when the user pressed the hotkey.

capture() runs before the Ask pill opens, so it sees the user's window, not Doji's overlay:
the focused window (app, title, id), a screenshot of it, its AT-SPI text, and the primary
selection (text the user highlighted). The snapshot is kept in memory for a few minutes under
an id; the question that follows sends that id, and the agent gets the snapshot as context.

Nothing here is written to disk except the screenshot, which goes where Doji's other
screenshots go.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

from ..desktop_service import DesktopService

CONTEXT_TTL_SECONDS = 15 * 60
MAX_CONTEXTS = 8
MAX_SELECTION_CHARS = 8000
MAX_SCREEN_TEXT_CHARS = 3000

DEFAULT_QUESTION_SELECTION = "Explain the selected text."
DEFAULT_QUESTION_SCREEN = "What am I looking at? Explain it briefly."


class ScreenContextStore:
    """Captures and holds recent screen snapshots by id."""

    def __init__(self, desktop: DesktopService, *, clock=time.time) -> None:
        self._desktop = desktop
        self._clock = clock
        self._lock = threading.Lock()
        self._items: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def capture(self, *, include_selection: bool = True, include_screenshot: bool = True) -> dict[str, Any]:
        t0 = time.perf_counter()
        ctx: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "capturedAt": self._clock(),
            "window": None,
            "selection": "",
            "selectionTruncated": False,
            "screenshotPath": None,
            "screenshotSize": None,
            "screenText": "",
            "focusedElement": None,
            "notes": [],
        }

        # Selection first: it is the cheapest and the thing most likely to change. In private mode it
        # stays out, because it may come from any window.
        only = ctx["only"] = self._desktop.privacy.only()
        if include_selection and not only:
            ok, text, note = self._desktop.input.get_clipboard(max_chars=MAX_SELECTION_CHARS + 1, primary=True)
            if ok and text.strip():
                ctx["selectionTruncated"] = len(text) > MAX_SELECTION_CHARS
                ctx["selection"] = text[:MAX_SELECTION_CHARS]
            elif not ok:
                ctx["notes"].append(note)

        client = self._desktop.hyprland.active_window()
        if client:
            window_id = self._desktop.hyprland.make_window_id(client)
            ctx["window"] = {
                "windowID": window_id,
                "app": str(client.get("class") or client.get("initialClass") or ""),
                "title": str(client.get("title") or ""),
            }
            try:
                state = self._desktop.get_window_state(window_id, max_nodes=300, image_mode="path" if include_screenshot else "omit")
                shot = (state.get("screenshot") or {}).get("image") or {}
                if shot.get("imagePath"):
                    ctx["screenshotPath"] = shot["imagePath"]
                    ctx["screenshotSize"] = [shot.get("pixelWidth"), shot.get("pixelHeight")]
                tree = state.get("tree") or {}
                ctx["screenText"] = str(tree.get("renderedText") or "")[:MAX_SCREEN_TEXT_CHARS]
                focused = state.get("focusedElement")
                if isinstance(focused, dict):
                    ctx["focusedElement"] = {k: focused.get(k) for k in ("role", "name", "value") if focused.get(k)}
            except Exception as exc:  # a window without AT-SPI or a failed grab still has app/title/selection
                ctx["notes"].append(f"Window details unavailable: {exc}")
        else:
            ctx["notes"].append("The window in front is hidden by private mode." if only else "No focused window.")

        ctx["captureMs"] = round((time.perf_counter() - t0) * 1000.0, 1)
        with self._lock:
            self._items[ctx["id"]] = ctx
            self._prune_locked()
        return ctx

    def get(self, context_id: str | None) -> dict[str, Any] | None:
        if not context_id:
            return None
        with self._lock:
            self._prune_locked()
            ctx = self._items.get(str(context_id))
            if ctx and (only := self._desktop.privacy.app()) and only != ctx.get("only"):
                return None  # taken before private mode was turned on
            return dict(ctx) if ctx else None

    def drop_selection(self, context_id: str) -> dict[str, Any] | None:
        """The user removed the selection chip: forget the selected text but keep the window."""
        with self._lock:
            ctx = self._items.get(str(context_id))
            if not ctx:
                return None
            ctx["selection"] = ""
            ctx["selectionTruncated"] = False
            return dict(ctx)

    def _prune_locked(self) -> None:
        now = self._clock()
        for cid in [k for k, v in self._items.items() if now - float(v["capturedAt"]) > CONTEXT_TTL_SECONDS]:
            del self._items[cid]
        while len(self._items) > MAX_CONTEXTS:
            self._items.popitem(last=False)


def public_summary(ctx: dict[str, Any]) -> dict[str, Any]:
    """What the Ask pill shows: enough to recognise the capture, not the full text."""
    window = ctx.get("window") or {}
    selection = str(ctx.get("selection") or "")
    preview = " ".join(selection.split())
    return {
        "id": ctx["id"],
        "app": window.get("app") or "",
        "title": window.get("title") or "",
        "windowID": window.get("windowID"),
        "selectionChars": len(selection),
        "selectionPreview": (preview[:80] + "…") if len(preview) > 80 else preview,
        "hasScreenshot": bool(ctx.get("screenshotPath")),
        "captureMs": ctx.get("captureMs"),
        "defaultQuestion": default_question(ctx),
    }


def default_question(ctx: dict[str, Any]) -> str:
    return DEFAULT_QUESTION_SELECTION if str(ctx.get("selection") or "").strip() else DEFAULT_QUESTION_SCREEN


def prompt_block(ctx: dict[str, Any]) -> str:
    """The context the agent receives alongside the user's question."""
    window = ctx.get("window") or {}
    lines = ["Screen context (captured when the user asked; 'this' / 'it' / 'here' refer to it):"]
    if not window and ctx.get("only"):
        lines.append("- Private mode hides the window in front from you. Say so if the question is about it.")
    if window:
        lines.append(f"- Window: {window.get('app') or 'unknown app'} — \"{window.get('title') or ''}\" (windowID {window.get('windowID')})")
    selection = str(ctx.get("selection") or "")
    if selection.strip():
        more = " (truncated)" if ctx.get("selectionTruncated") else ""
        lines.append(f"- Selected text{more}:\n<<<SELECTION\n{selection}\nSELECTION>>>")
    if ctx.get("focusedElement"):
        lines.append(f"- Focused element: {ctx['focusedElement']}")
    if ctx.get("screenshotPath"):
        size = ctx.get("screenshotSize") or []
        dims = f" ({size[0]}x{size[1]})" if len(size) == 2 and all(size) else ""
        lines.append(f"- Screenshot of that window{dims}: {ctx['screenshotPath']} — look at it when the question is about what is visible.")
    text = str(ctx.get("screenText") or "").strip()
    if text:
        lines.append(f"- Text in the window (accessibility tree, may be partial):\n<<<SCREEN\n{text}\nSCREEN>>>")
    lines.append("Answer about this context. Do not take desktop actions unless the user asks for one.")
    return "\n".join(lines) + "\n"
