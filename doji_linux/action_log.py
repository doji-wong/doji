"""Action log and undo for desktop actions.

Every desktop action goes through DesktopService: built-in commands, learned-skill replays, and
the coding agent's tool calls (which arrive over HTTP). instrument() wraps those methods so each
one is recorded with what it changed and, when possible, how to put it back.

Actions are grouped by run: AgentRouteService opens a group for each request, and actions taken
while it is open (including tool calls the coding agent makes on other threads) join it. "Undo"
reverses the latest group's reversible actions in reverse order. Actions that can't be reversed
(typed text, clicks, closed windows, opened pages) are recorded too, marked with the reason, so
undo never pretends.

Only the outermost call is recorded: a recipe like search_web that types and presses keys is one
entry, not five.

The same wrapper asks the gate (run_gate.py) first, so Stop and "the user took over" hold for
every action, whoever asked for it, and then the guard (guard.py), which refuses some steps and
waits for the user's yes before others.
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

MAX_GROUPS = 30
MAX_ENTRIES_PER_GROUP = 60

Undo = Callable[[], Any]


@dataclass
class ActionEntry:
    id: str
    tool: str
    description: str
    at: float
    ok: bool = True
    reversible: bool = False
    undoLabel: str = ""
    irreversibleReason: str = ""
    undone: bool = False
    undoError: str = ""


@dataclass
class ActionGroup:
    id: str
    label: str
    source: str
    startedAt: float
    endedAt: float | None = None
    entries: list[ActionEntry] = field(default_factory=list)

    def reversible_pending(self) -> list[ActionEntry]:
        return [e for e in self.entries if e.reversible and not e.undone and e.ok]


class ActionLog:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._groups: deque[ActionGroup] = deque(maxlen=MAX_GROUPS)
        self._open: list[str] = []  # stack of open group ids; actions join the newest
        self._undos: dict[str, Undo] = {}
        self._local = threading.local()
        self._blocks: list[str] = []  # reasons; while any is set, desktop actions are refused

    # -- groups -------------------------------------------------------------

    def begin_group(self, label: str, source: str = "run") -> str:
        gid = uuid.uuid4().hex[:10]
        with self._lock:
            self._groups.append(ActionGroup(id=gid, label=label[:160], source=source, startedAt=self._clock()))
            self._open.append(gid)
        return gid

    def end_group(self, gid: str) -> ActionGroup | None:
        with self._lock:
            if gid in self._open:
                self._open.remove(gid)
            group = self._find(gid)
            if group is None:
                return None
            group.endedAt = self._clock()
            if not group.entries:
                # Runs that did nothing to the desktop (answers, observations) leave no trace.
                self._groups.remove(group)
                return None
            return group

    def _find(self, gid: str) -> ActionGroup | None:
        return next((g for g in self._groups if g.id == gid), None)

    # -- blocking (plan-only runs) -------------------------------------------

    @contextlib.contextmanager
    def blocking(self, reason: str):
        """Refuse every instrumented desktop action while the block is held.

        Used while a coding agent writes a plan: it may observe the desktop, but its tool calls
        (in-process or over HTTP/MCP, on any thread) can't change anything.
        """
        with self._lock:
            self._blocks.append(reason)
        try:
            yield
        finally:
            with self._lock:
                self._blocks.remove(reason)

    @property
    def block_reason(self) -> str | None:
        with self._lock:
            return self._blocks[-1] if self._blocks else None

    # -- recording --------------------------------------------------------------

    @property
    def depth(self) -> int:
        return getattr(self._local, "depth", 0)

    def _enter(self) -> None:
        self._local.depth = self.depth + 1

    def _exit(self) -> None:
        self._local.depth = max(0, self.depth - 1)

    def record(
        self,
        tool: str,
        description: str,
        *,
        ok: bool = True,
        undo: Undo | None = None,
        undo_label: str = "",
        reason: str = "",
    ) -> ActionEntry:
        entry = ActionEntry(
            id=uuid.uuid4().hex[:10],
            tool=tool,
            description=description[:200],
            at=self._clock(),
            ok=ok,
            reversible=undo is not None and ok,
            undoLabel=undo_label[:160] if undo is not None else "",
            irreversibleReason="" if undo is not None else (reason or "Doji can't reverse this.")[:160],
        )
        with self._lock:
            group = self._find(self._open[-1]) if self._open else None
            if group is None:
                # A direct API call outside any run gets a group of its own.
                group = ActionGroup(id=uuid.uuid4().hex[:10], label=description[:160], source="api", startedAt=entry.at, endedAt=entry.at)
                self._groups.append(group)
            if len(group.entries) < MAX_ENTRIES_PER_GROUP:
                group.entries.append(entry)
                if entry.reversible and undo is not None:
                    self._undos[entry.id] = undo
            self._prune_undos_locked()
        return entry

    def bring_back(self, gid: str, label: str, at: float, tool: str, description: str, undo: Undo, undo_label: str) -> None:
        """A group from before Doji started again. Only what is kept on the disk can still be undone."""
        entry = ActionEntry(id=uuid.uuid4().hex[:10], tool=tool, description=description[:200], at=at, reversible=True, undoLabel=undo_label[:160])
        with self._lock:
            self._groups.append(ActionGroup(id=gid, label=label[:160], source="run", startedAt=at, endedAt=at, entries=[entry]))
            self._undos[entry.id] = undo

    def _prune_undos_locked(self) -> None:
        live = {e.id for g in self._groups for e in g.entries}
        for eid in [k for k in self._undos if k not in live]:
            del self._undos[eid]

    # -- undo -------------------------------------------------------------------

    def undo_group(self, gid: str | None = None) -> dict[str, Any]:
        """Undo one group (default: the latest with something left to undo)."""
        with self._lock:
            if gid:
                group = self._find(gid)
            else:
                group = next((g for g in reversed(self._groups) if g.id not in self._open and g.reversible_pending()), None)
            if group is None:
                return {"ok": False, "summary": "Nothing to undo.", "undone": [], "failed": [], "skipped": []}
            if group.id in self._open:
                return {"ok": False, "summary": "That run is still going; stop it first.", "undone": [], "failed": [], "skipped": []}
            pending = list(reversed(group.reversible_pending()))
            skipped = [e.description for e in group.entries if not e.reversible and e.ok]
        undone: list[str] = []
        failed: list[str] = []
        self._enter()  # undo steps call DesktopService too; don't log them as new actions
        try:
            for entry in pending:
                fn = self._undos.get(entry.id)
                try:
                    if fn is None:
                        raise RuntimeError("undo information expired")
                    result = fn()
                    if isinstance(result, dict) and result.get("ok") is False:
                        raise RuntimeError(str(result.get("summary") or "failed"))
                    entry.undone = True
                    undone.append(entry.undoLabel)
                except Exception as exc:
                    entry.undoError = str(exc)[:160]
                    failed.append(f"{entry.undoLabel}: {exc}")
        finally:
            self._exit()
        parts = []
        if undone:
            parts.append("Undid: " + "; ".join(undone) + ".")
        if failed:
            parts.append("Couldn't undo: " + "; ".join(failed) + ".")
        if skipped:
            parts.append("Can't be undone: " + "; ".join(skipped[:4]) + ("…" if len(skipped) > 4 else "") + ".")
        if not parts:
            parts.append("Nothing in that run can be undone.")
        return {"ok": bool(undone) and not failed, "summary": " ".join(parts), "groupId": group.id, "undone": undone, "failed": failed, "skipped": skipped}

    def groups(self, limit: int = MAX_GROUPS) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for g in list(self._groups)[-limit:][::-1]:
                d = asdict(g)
                d["open"] = g.id in self._open
                d["undoable"] = len(g.reversible_pending())
                out.append(d)
            return out

    def group_summary(self, gid: str | None) -> dict[str, Any] | None:
        with self._lock:
            g = self._find(gid) if gid else None
            if g is None:
                return None
            return {"groupId": g.id, "actions": len(g.entries), "undoable": len(g.reversible_pending())}

    def clear(self) -> None:
        with self._lock:
            self._groups = deque((g for g in self._groups if g.id in self._open), maxlen=MAX_GROUPS)
            self._prune_undos_locked()


# ---------------------------------------------------------------------------
# Instrumentation: what each DesktopService action changes and how to reverse it
# ---------------------------------------------------------------------------

_IRREVERSIBLE = {
    "click": "Clicks can't be undone.",
    "type_text": "Typed text can't be undone by Doji (try Ctrl+Z in the app).",
    "clear_and_type": "Typed text can't be undone by Doji (try Ctrl+Z in the app).",
    "type_in_terminal": "Commands typed in a terminal can't be undone.",
    "press_key": "Key presses can't be undone.",
    "scroll": "Scrolling isn't tracked.",
    "pointer_drag": "Drags inside apps can't be undone.",
    "mouse_down": "Mouse presses can't be undone.",
    "mouse_up": "Mouse presses can't be undone.",
    "move_mouse": "Pointer moves aren't tracked.",
    "set_value": "Changed values can't be undone by Doji.",
    "perform_secondary_action": "App actions can't be undone by Doji.",
    "find_in_app": "Search boxes aren't tracked.",
    "close_window": "Closed windows can't be reopened.",
    "open_url": "Opened pages stay open; close the tab yourself.",
    "search_web": "Opened pages stay open; close the tab yourself.",
    "search_site": "Opened pages stay open; close the tab yourself.",
    "play_youtube": "Opened pages stay open; close the tab yourself.",
    "open_file": "The file's app stays open.",
    "trigger_omarchy_action": "Omarchy actions can't be undone by Doji.",
}

_MUSIC_INVERSE = {"play": "pause", "pause": "play", "playPause": "playPause", "toggle": "playPause", "next": "previous", "previous": "next"}


def _active_window_id(desktop: Any) -> str | None:
    try:
        client = desktop.hyprland.active_window()
        return desktop.hyprland.make_window_id(client) if client else None
    except Exception:
        return None


def _resolve(desktop: Any, ref: Any) -> dict[str, Any] | None:
    try:
        return desktop.hyprland.resolve_window(str(ref))
    except Exception:
        return None


def _active_workspace(desktop: Any) -> str | None:
    try:
        data = desktop.hyprland._hyprctl_json("activeworkspace")
        return str(data.get("name") or data.get("id")) if isinstance(data, dict) else None
    except Exception:
        return None


def _planner(name: str, desktop: Any, a: dict[str, Any]) -> tuple[str, Callable[[Any], tuple[Undo | None, str, str]]]:
    """For one call: its description, and a function from its result to (undo, undo label, reason)."""

    def irreversible(desc: str) -> tuple[str, Callable[[Any], tuple[Undo | None, str, str]]]:
        return desc, lambda _r: (None, "", _IRREVERSIBLE.get(name, "Doji can't reverse this."))

    if name == "switch_workspace":
        before = _active_workspace(desktop)
        ws = a.get("workspace")
        return f"Switched to workspace {ws}", lambda _r: (
            (lambda: desktop.switch_workspace(before)), f"back to workspace {before}", ""
        ) if before and str(before) != str(ws) else (None, "", "Was already on that workspace.")

    if name in ("move_to_workspace", "fetch_window"):
        win = _resolve(desktop, a.get("window_ref"))
        active_ws = _active_workspace(desktop)
        if not win:
            return irreversible(f"{'Moved' if name == 'move_to_workspace' else 'Fetched'} {a.get('window_ref')}")
        wid, ws, title = win["windowID"], win.get("workspace"), win.get("title") or win.get("bundleID")
        follow = bool(a.get("follow"))
        desc = f"Moved {title} to workspace {a.get('workspace')}" if name == "move_to_workspace" else f"Brought {title} here"

        def undo_move() -> Any:
            res = desktop.move_to_workspace(wid, str(ws), follow=False)
            if (follow or name == "fetch_window") and active_ws and _active_workspace(desktop) != active_ws:
                desktop.switch_workspace(active_ws)
            return res

        return desc, lambda _r: (undo_move, f"moved {title} back to workspace {ws}", "") if ws else (None, "", "Its workspace was unknown.")

    if name in ("set_window_frame", "drag_window", "resize_window"):
        win = _resolve(desktop, a.get("window_ref"))
        if not win:
            return irreversible(f"Moved/resized {a.get('window_ref')}")
        wid, frame, title = win["windowID"], dict(win.get("frameAppKit") or {}), win.get("title") or win.get("bundleID")
        desc = f"{'Resized' if name == 'resize_window' else 'Moved'} {title}"
        if not win.get("floating"):
            return desc, lambda _r: (None, "", "The window was tiled; Doji can't re-tile it.")
        return desc, lambda _r: (
            (lambda: desktop.set_window_frame(wid, frame["x"], frame["y"], frame["width"], frame["height"])),
            f"put {title} back where it was",
            "",
        )

    if name == "toggle_fullscreen":
        win = _resolve(desktop, a.get("window_ref"))
        mode = a.get("mode") or "maximized"
        if not win:
            return irreversible(f"Toggled {mode} on {a.get('window_ref')}")
        wid, title = win["windowID"], win.get("title") or win.get("bundleID")
        return f"Toggled {mode} on {title}", lambda _r: ((lambda: desktop.toggle_fullscreen(wid, mode)), f"toggled {mode} back on {title}", "")

    if name == "volume_control":
        act = str(a.get("action") or "").lower()
        if act in ("get", "status", ""):
            return "", lambda _r: (None, "", "")  # read-only: not recorded
        try:
            before = desktop.input.volume_control("get")
        except Exception:
            before = {}
        vol, muted = before.get("volume"), before.get("muted")

        def undo_volume() -> Any:
            if vol is not None:
                desktop.volume_control("set", int(vol))
            if muted is not None:
                return desktop.volume_control("mute" if muted else "unmute")
            return {"ok": True}

        label = f"volume back to {vol}%" + (" (muted)" if muted else "") if vol is not None else "volume back"
        return f"Volume {act} {a.get('amount', '') if act in ('up', 'down', 'set') else ''}".strip(), lambda _r: (
            (undo_volume, label, "") if vol is not None or muted is not None else (None, "", "The previous volume was unknown.")
        )

    if name == "set_clipboard":
        try:
            ok, text, _ = desktop.input.get_clipboard()
        except Exception:
            ok, text = False, ""
        return "Replaced the clipboard", lambda _r: (
            ((lambda: desktop.set_clipboard(text)), "restored the previous clipboard", "") if ok and text else (None, "", "The previous clipboard wasn't text.")
        )

    if name == "music_control":
        act = str(a.get("action") or "")
        inverse = _MUSIC_INVERSE.get(act)
        return f"Music: {act}", lambda _r: (
            ((lambda: desktop.music_control(inverse, a.get("app_hint"))), f"music: {inverse}", "") if inverse else (None, "", "Stopped playback can't be resumed exactly.")
        )

    if name == "open_app":
        prev = _active_window_id(desktop)
        query = a.get("query")

        def finish(result: Any) -> tuple[Undo | None, str, str]:
            res = result if isinstance(result, dict) else {}
            wins = res.get("windows") or []
            if res.get("launched") and wins:
                wid = wins[0]["windowID"]
                return (lambda: desktop.close_window(wid)), f"closed the {res.get('appName') or query} window it opened", ""
            if prev and (not wins or wins[0].get("windowID") != prev):
                return (lambda: desktop.hyprland.focus_window(prev)), "refocused the previous window", ""
            return None, "", "Nothing changed."

        return f"Opened {query}", finish

    if name == "highlight_window":
        prev = _active_window_id(desktop)
        return f"Focused {a.get('window_ref')}", lambda _r: (
            ((lambda: desktop.hyprland.focus_window(prev)), "refocused the previous window", "") if prev else (None, "", "No window had focus before.")
        )

    desc_target = a.get("window_ref") or a.get("query") or a.get("url") or a.get("path") or a.get("action") or ""
    return irreversible(f"{name.replace('_', ' ').capitalize()} {desc_target}".strip())


# Tools whose effect undo can usually reverse (replayable-skill names and desktop method names).
UNDOABLE_TOOLS = frozenset({
    "switch_workspace", "move_to_workspace", "fetch_window", "set_window_frame", "drag_window", "resize_window",
    "toggle_fullscreen", "volume_control", "set_clipboard", "music_control", "open_app", "highlight_window",
})

INSTRUMENTED = (
    "switch_workspace", "move_to_workspace", "fetch_window", "set_window_frame", "drag_window", "resize_window",
    "toggle_fullscreen", "volume_control", "set_clipboard", "music_control", "open_app", "highlight_window",
    *_IRREVERSIBLE.keys(),
)

# The ones that use Doji's mouse or keyboard. When the user's hand comes in the middle of one, Doji pauses.
HANDS = frozenset({
    "click", "move_mouse", "pointer_drag", "mouse_down", "mouse_up", "scroll", "type_text", "clear_and_type", "type_in_terminal",
    "press_key", "find_in_app",
})


def instrument(desktop: Any, log: ActionLog) -> None:
    """Wrap the desktop's action methods (on this instance) so each call is recorded in `log`."""
    if getattr(desktop, "_action_log", None) is log:
        return
    desktop._action_log = log
    for name in INSTRUMENTED:
        original = getattr(desktop, name, None)
        if original is None or not callable(original):
            continue
        try:
            sig = inspect.signature(original)
        except (TypeError, ValueError):
            continue
        setattr(desktop, name, _wrap(name, original, sig, desktop, log))


def _wrap(name: str, original: Callable[..., Any], sig: inspect.Signature, desktop: Any, log: ActionLog) -> Callable[..., Any]:
    @functools.wraps(original)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        gate = getattr(desktop, "gate", None)
        if log.depth > 0:
            # Part of a bigger action: go on unless the user stopped it or took over meanwhile.
            if gate is not None and not gate.may_go_on():
                return {"ok": False, "blocked": True, "summary": "Stopped halfway."}
            return original(*args, **kwargs)
        blocked = log.block_reason or (gate.enter(hands=name in HANDS) if gate is not None else None)
        if blocked:
            return {"ok": False, "blocked": True, "summary": blocked}
        try:
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            params = dict(bound.arguments)
        except TypeError:
            params = dict(kwargs)
        privacy = getattr(desktop, "privacy", None)
        if privacy is not None and (hidden := privacy.refuses(name, params)):
            if gate is not None:
                gate.leave()
            return {"ok": False, "blocked": True, "summary": hidden}
        guard = getattr(desktop, "guard", None)
        stop = guard.review(name, params) if guard is not None else None
        if stop is not None:
            gate.leave()
            return stop
        try:
            description, finish = _planner(name, desktop, params)
        except Exception:
            description, finish = f"{name} (untracked)", (lambda _r: (None, "", "Doji couldn't read the state before this action."))
        log._enter()
        try:
            result = original(*args, **kwargs)
        except Exception:
            log._exit()
            if gate is not None:
                gate.leave()
            if description:
                log.record(name, description, ok=False, reason="The action failed.")
            raise
        log._exit()
        if gate is not None and (why := gate.leave()):
            result = {"ok": False, "blocked": True, "summary": why}
        if description:
            ok = not (isinstance(result, dict) and result.get("ok") is False)
            try:
                undo, label, reason = finish(result)
            except Exception:
                undo, label, reason = None, "", "Doji couldn't work out how to reverse this."
            log.record(name, description, ok=ok, undo=undo, undo_label=label, reason=reason)
        return result

    return wrapper
