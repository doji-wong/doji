"""AT-SPI2 accessibility tree inspection and semantic action execution for Arch Linux."""

from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from typing import Any, Callable

try:
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi, Gio, GLib

    ATSPI_IMPORT_OK = True
except Exception:
    Atspi = None  # type: ignore[assignment]
    ATSPI_IMPORT_OK = False

# Apps report "no position" for hidden elements as a huge negative number.
_MAX_COORDINATE = 100_000
# How far focused_element() looks; password prompts are small, big windows would take too long.
_FOCUS_SEARCH_NODES = 80
_FOCUS_SEARCH_SECONDS = 0.08
# Typing into what has the focus looks further: a web page is big, and a wrong guess types into a page's shortcuts.
_TYPING_SEARCH_NODES = 3000
_TYPING_SEARCH_SECONDS = 0.5


def accessibility_bus_reachable() -> bool:
    """True when the accessibility bus answers.

    libatspi aborts the whole process when it can't connect, so ask first.
    """
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress",
            None, GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 1500, None,
        )
        address = str(reply.unpack()[0])
    except Exception:
        return False
    for part in address.split(";"):
        kind, _, options = part.partition(":")
        values = dict(item.split("=", 1) for item in options.split(",") if "=" in item)
        target = values.get("path") or ("\0" + values["abstract"] if values.get("abstract") else "")
        if kind != "unix" or not target:
            continue
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.5)
                probe.connect(target)
            return True
        except OSError:
            continue
    return False


@dataclass
class AtspiNodeRef:
    index: int
    accessible: Any
    dto: dict[str, Any]


class AtspiBackend:
    """Walks AT-SPI2 trees for a target window and exposes indexed Doji nodes."""

    def __init__(self) -> None:
        self._last_nodes_by_window: dict[str, dict[int, AtspiNodeRef]] = {}
        self._bus_ok = False
        self._bus_checked_at = 0.0
        # True in private mode: no text at all rather than perhaps that of another app's window.
        self.sure: Callable[[], bool] = lambda: False

    def is_available(self) -> bool:
        if not ATSPI_IMPORT_OK or Atspi is None:
            return False
        if not self._bus_ok and (not self._bus_checked_at or time.monotonic() - self._bus_checked_at > 15.0):
            self._bus_checked_at = time.monotonic()
            self._bus_ok = accessibility_bus_reachable()
        return self._bus_ok

    def capture_window_tree(
        self,
        window: dict[str, Any],
        max_nodes: int = 250,
    ) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
        """Return (tree_dto, focused_element_dto, notes)."""
        notes: list[str] = []
        empty_focused = {
            "index": None,
            "displayRole": None,
            "title": None,
            "description": None,
            "secondaryActions": [],
        }

        if not self.is_available():
            notes.append("PyGObject Atspi is unavailable; using Hyprland window metadata and screenshots.")
            return self._empty_tree(), empty_focused, notes

        target_pid = int(window.get("pid") or 0)
        target_title = str(window.get("title") or "").strip().lower()
        window_id = str(window.get("windowID") or "")

        try:
            desktop = Atspi.get_desktop(0)
            if desktop is None:
                notes.append("AT-SPI2 desktop returned None.")
                return self._empty_tree(), empty_focused, notes

            app_node = self._find_app_for_pid(desktop, target_pid, "" if self.sure() else str(window.get("bundleID") or ""))
            if app_node is None:
                notes.append(
                    "No AT-SPI2 accessibility tree exposed for this app (enable toolkit-accessibility or use screenshot coordinates)."
                )
                return self._empty_tree(), empty_focused, notes

            root_window = self._find_window_in_app(app_node, target_title, sure=self.sure())
            if root_window is None:
                notes.append("Matched AT-SPI2 app, but it exposed no window children.")
                return self._empty_tree(), empty_focused, notes

            origin = self._window_origin(root_window, window)
            nodes: list[dict[str, Any]] = []
            refs: dict[int, AtspiNodeRef] = {}
            rendered_lines: list[str] = []
            focused = dict(empty_focused)
            truncated = False

            stack: list[tuple[Any, int]] = [(root_window, 0)]
            while stack:
                if len(nodes) >= max_nodes:
                    truncated = True
                    break
                acc, depth = stack.pop()
                if acc is None or depth > 14:
                    continue

                dto = self._serialize_accessible(acc, index=len(nodes), origin=origin)
                if dto is not None:
                    idx = dto["index"]
                    nodes.append(dto)
                    refs[idx] = AtspiNodeRef(index=idx, accessible=acc, dto=dto)

                    label = dto.get("title") or dto.get("description") or (dto.get("value") or {}).get("preview")
                    if label:
                        rendered_lines.append(f"[{idx}] {dto['displayRole']}: {label}")
                    if "focused" in dto.get("flags", []):
                        focused = {
                            "index": idx,
                            "displayRole": dto["displayRole"],
                            "title": dto.get("title"),
                            "description": dto.get("description"),
                            "secondaryActions": dto.get("secondaryActions", []),
                        }

                try:
                    child_count = min(int(acc.get_child_count()), 120)
                except Exception:
                    child_count = 0
                for i in range(child_count - 1, -1, -1):
                    try:
                        child = acc.get_child_at_index(i)
                        if child is not None:
                            stack.append((child, depth + 1))
                    except Exception:
                        continue

            if window_id:
                self._last_nodes_by_window[window_id] = refs

            tree_dto = {
                "nodeCount": len(nodes),
                "truncated": truncated,
                "renderedText": "\n".join(rendered_lines[:150]),
                "nodes": nodes,
            }
            return tree_dto, focused, notes
        except Exception as exc:
            notes.append(f"AT-SPI2 traversal fell back cleanly: {exc}")
            return self._empty_tree(), empty_focused, notes

    # -- single elements, for guard.py ---------------------------------------------------

    def _root_of(self, window: dict[str, Any]) -> Any | None:
        if not self.is_available():
            return None
        desktop = Atspi.get_desktop(0)
        app = self._find_app_for_pid(desktop, int(window.get("pid") or 0), "") if desktop is not None else None
        return self._find_window_in_app(app, str(window.get("title") or "").strip().lower()) if app is not None else None

    @staticmethod
    def _role_and_name(acc: Any) -> dict[str, str]:
        return {"role": (acc.get_role_name() or "").strip().lower(), "name": (acc.get_name() or "").strip()}

    def element_at(self, window: dict[str, Any], x: float, y: float) -> dict[str, str] | None:
        """{role, name} of what is at a point on the desktop, when the app tells."""
        try:
            root = self._root_of(window)
            if root is None:
                return None
            ox, oy = self._window_origin(root, window)
            found = None
            box: Any = root
            for _ in range(12):  # each toolkit answers with the next inner box or with the element itself
                inner = box.get_component_iface()
                inner = inner.get_accessible_at_point(int(x - ox), int(y - oy), Atspi.CoordType.WINDOW) if inner is not None else None
                if inner is None or inner == box:
                    break
                found = box = inner
            return self._role_and_name(found) if found is not None else None
        except Exception:
            return None

    def _find_focused(self, window: dict[str, Any], nodes: int, seconds: float) -> Any | None:
        try:
            root = self._root_of(window)
            stack, seen, until = [root] if root is not None else [], 0, time.monotonic() + seconds
            while stack and seen < nodes and time.monotonic() < until:
                acc = stack.pop()
                seen += 1
                states = acc.get_state_set()
                if states is not None and states.contains(Atspi.StateType.FOCUSED):
                    return acc
                for i in range(min(int(acc.get_child_count()), 40) - 1, -1, -1):
                    child = acc.get_child_at_index(i)
                    if child is not None:
                        stack.append(child)
        except Exception:
            return None
        return None

    def focused_element(self, window: dict[str, Any]) -> dict[str, str] | None:
        """{role, name} of what has the keyboard in a small window, when the app tells."""
        acc = self._find_focused(window, _FOCUS_SEARCH_NODES, _FOCUS_SEARCH_SECONDS)
        try:
            return self._role_and_name(acc) if acc is not None else None
        except Exception:
            return None

    def focus_takes_text(self, window: dict[str, Any]) -> bool | None:
        """Does a text box have the keyboard? None when the app doesn't tell (a web page may not)."""
        acc = self._find_focused(window, _TYPING_SEARCH_NODES, _TYPING_SEARCH_SECONDS)
        if acc is None:
            return None
        try:
            states = acc.get_state_set()
            return bool(states is not None and states.contains(Atspi.StateType.EDITABLE))
        except Exception:
            return None

    def get_cached_node(self, window_id: str, element_index: int) -> AtspiNodeRef | None:
        return self._last_nodes_by_window.get(window_id, {}).get(element_index)

    @staticmethod
    def _extents(acc: Any) -> tuple[float, float, float, float] | None:
        """An element's (x, y, width, height) inside its window.

        Wayland apps don't know where their window is on the screen, so screen positions are
        wrong there (0,0 or window-relative). Positions inside the window are always right.
        """
        try:
            comp = acc.get_component_iface()
            rect = comp.get_extents(Atspi.CoordType.WINDOW) if comp is not None else None
        except Exception:
            return None
        if rect is None or rect.width <= 0 or rect.height <= 0:
            return None
        if abs(rect.x) > _MAX_COORDINATE or abs(rect.y) > _MAX_COORDINATE:
            return None
        return float(rect.x), float(rect.y), float(rect.width), float(rect.height)

    @classmethod
    def _window_origin(cls, root: Any, window: dict[str, Any]) -> tuple[float, float]:
        """What to add to a position inside the window to get a position on the desktop."""
        frame = window.get("frameAppKit") or {}
        x, y = float(frame.get("x") or 0.0), float(frame.get("y") or 0.0)
        box = cls._extents(root)
        if box is not None:
            # A window that draws its own shadow counts from the shadow's edge; Hyprland doesn't.
            x -= max(0.0, box[2] - float(frame.get("width") or box[2])) * 0.5
            y -= max(0.0, box[3] - float(frame.get("height") or box[3])) * 0.5
        return x, y

    def element_frame(self, window: dict[str, Any], element_index: int) -> dict[str, float] | None:
        """Where a listed element is on the desktop now: it may have moved since it was listed."""
        ref = self.get_cached_node(str(window.get("windowID") or ""), element_index)
        if ref is None:
            return None
        box = self._extents(ref.accessible) if ref.accessible is not None else None
        root = self.get_cached_node(str(window.get("windowID") or ""), 0)
        if box is None or root is None or root.accessible is None:
            return ref.dto.get("frameAppKit")
        ox, oy = self._window_origin(root.accessible, window)
        return {"x": box[0] + ox, "y": box[1] + oy, "width": box[2], "height": box[3]}

    def perform_action(self, window_id: str, element_index: int, action_name: str | None = None) -> tuple[bool, str]:
        ref = self.get_cached_node(window_id, element_index)
        if ref is None:
            return False, f"Element index {element_index} is not cached for window {window_id}."
        try:
            action_iface = ref.accessible.get_action_iface()
            if action_iface is None:
                return False, "Target AT-SPI2 element does not implement Action."
            n = int(action_iface.get_n_actions())
            if n <= 0:
                return False, "Target AT-SPI2 element exposes 0 actions."
            chosen = 0
            if action_name:
                wanted = action_name.strip().lower()
                found = None
                for i in range(n):
                    name = (action_iface.get_action_name(i) or "").strip().lower()
                    if name == wanted or wanted in name:
                        found = i
                        break
                if found is None:
                    return False, f"Action '{action_name}' not exposed by element {element_index}."
                chosen = found
            ok = bool(action_iface.do_action(chosen))
            actual_name = action_iface.get_action_name(chosen) or f"action_{chosen}"
            return ok, f"AT-SPI2 do_action('{actual_name}') -> {ok}"
        except Exception as exc:
            return False, f"AT-SPI2 action error: {exc}"

    def set_value(self, window_id: str, element_index: int, value: str) -> tuple[bool, str]:
        ref = self.get_cached_node(window_id, element_index)
        if ref is None:
            return False, f"Element index {element_index} is not cached for window {window_id}."
        try:
            editable = ref.accessible.get_editable_text_iface()
            if editable is not None:
                ok = bool(editable.set_text_contents(value))
                return ok, f"AT-SPI2 EditableText.set_text_contents -> {ok}"
            val_iface = ref.accessible.get_value_iface()
            if val_iface is not None:
                numeric = float(value)
                ok = bool(val_iface.set_current_value(numeric))
                return ok, f"AT-SPI2 Value.set_current_value({numeric}) -> {ok}"
            return False, "Target AT-SPI2 element supports neither EditableText nor Value."
        except Exception as exc:
            return False, f"AT-SPI2 set_value error: {exc}"

    @staticmethod
    def _empty_tree() -> dict[str, Any]:
        return {"nodeCount": 0, "truncated": False, "renderedText": "", "nodes": []}

    @staticmethod
    def _find_app_for_pid(desktop: Any, target_pid: int, bundle_id: str) -> Any | None:
        count = int(desktop.get_child_count())
        name_fallback = None
        needle = bundle_id.lower()
        for i in range(count):
            try:
                app = desktop.get_child_at_index(i)
                if app is None:
                    continue
                if target_pid and int(app.get_process_id()) == target_pid:
                    return app
                app_name = (app.get_name() or "").lower()
                if needle and app_name and (needle in app_name or app_name in needle):
                    name_fallback = app
            except Exception:
                continue
        return name_fallback

    @staticmethod
    def _find_window_in_app(app_node: Any, target_title: str, sure: bool = False) -> Any | None:
        """`sure`: no best guess. One program may have windows of several apps (a browser and its web apps)."""
        count = int(app_node.get_child_count())
        if count <= 0:
            return None
        if sure:
            windows = [w for i in range(count) if (w := app_node.get_child_at_index(i)) is not None]
            same = [w for w in windows if (w.get_name() or "").strip().lower() == target_title]
            return same[0] if len(same) == 1 else windows[0] if len(windows) == 1 else None
        first = None
        for i in range(count):
            try:
                child = app_node.get_child_at_index(i)
                if child is None:
                    continue
                if first is None:
                    first = child
                name = (child.get_name() or "").strip().lower()
                if target_title and name and (target_title in name or name in target_title):
                    return child
            except Exception:
                continue
        return first

    @classmethod
    def _serialize_accessible(cls, acc: Any, index: int, origin: tuple[float, float] = (0.0, 0.0)) -> dict[str, Any] | None:
        try:
            role = (acc.get_role_name() or "unknown").strip()
            name = (acc.get_name() or "").strip() or None
            desc = (acc.get_description() or "").strip() or None

            flags: list[str] = []
            state_set = acc.get_state_set()
            if state_set is not None:
                for state_name, enum_val in (
                    ("focused", Atspi.StateType.FOCUSED),
                    ("focusable", Atspi.StateType.FOCUSABLE),
                    ("selected", Atspi.StateType.SELECTED),
                    ("editable", Atspi.StateType.EDITABLE),
                    ("enabled", Atspi.StateType.ENABLED),
                    ("visible", Atspi.StateType.VISIBLE),
                    ("showing", Atspi.StateType.SHOWING),
                ):
                    if state_set.contains(enum_val):
                        flags.append(state_name)

            actions: list[str] = []
            try:
                action_iface = acc.get_action_iface()
                if action_iface is not None:
                    for i in range(min(int(action_iface.get_n_actions()), 10)):
                        aname = (action_iface.get_action_name(i) or "").strip()
                        if aname:
                            actions.append(aname)
                    if actions:
                        flags.append("actionable")
            except Exception:
                pass

            value_dto = None
            try:
                text_iface = acc.get_text_iface() if "password" not in role.lower() else None
                if text_iface is not None:
                    n_chars = int(text_iface.get_character_count())
                    if n_chars > 0:
                        raw_text = text_iface.get_text(0, min(n_chars, 200))
                        value_dto = {
                            "kind": "string",
                            "preview": raw_text,
                            "length": n_chars,
                            "truncated": n_chars > 200,
                        }
            except Exception:
                pass

            frame_dto = None
            box = cls._extents(acc)
            if box is not None:
                frame_dto = {"x": box[0] + origin[0], "y": box[1] + origin[1], "width": box[2], "height": box[3]}

            if not name and not desc and value_dto is None and not actions and frame_dto is None:
                return None

            return {
                "index": index,
                "displayRole": role,
                "title": name,
                "description": desc,
                "value": value_dto,
                "flags": flags,
                "secondaryActions": actions,
                "frameAppKit": frame_dto,
            }
        except Exception:
            return None
