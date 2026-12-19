"""What is in a window on macOS, by name, from Doji's Mac app (mac/Sources/Elements.swift).

It answers like linux/atspi.py and uses the same names for buttons and fields, so the guard and the agents need only one set.
"""

from __future__ import annotations

from typing import Any, Callable

from ..linux.atspi import AtspiBackend, AtspiNodeRef
from .app_line import AppError, AppLine

_ROLES = {
    "AXButton": "push button", "AXMenuButton": "push button", "AXPopUpButton": "combo box", "AXLink": "link", "AXCheckBox": "check box", "AXRadioButton": "radio button",
    "AXMenuItem": "menu item", "AXMenuBarItem": "menu item", "AXMenu": "menu", "AXTextField": "entry", "AXSearchField": "entry", "AXTextArea": "text", "AXComboBox": "combo box",
    "AXStaticText": "label", "AXHeading": "heading", "AXImage": "image", "AXWindow": "frame", "AXWebArea": "document web", "AXSlider": "slider", "AXTabGroup": "page tab list",
    "AXRow": "table row", "AXCell": "table cell", "AXToolbar": "tool bar", "AXSwitch": "toggle button", "AXTable": "table", "AXOutline": "tree", "AXList": "list",
    "AXSheet": "dialog", "AXDialog": "dialog", "AXProgressIndicator": "progress bar", "AXIncrementor": "spin button", "AXDisclosureTriangle": "toggle button",
}
_SUBROLES = {
    "AXSecureTextField": "password text", "AXSearchField": "entry", "AXSwitch": "toggle button", "AXToggle": "toggle button", "AXTabButton": "page tab", "AXCloseButton": "push button",
    "AXDialog": "dialog", "AXSystemDialog": "dialog",
}


def role(one: dict[str, Any]) -> str:
    """AXButton -> "push button". What isn't in the list keeps its own name, in small letters."""
    main, sub = str(one.get("role") or ""), str(one.get("subrole") or "")
    return _SUBROLES.get(sub) or _ROLES.get(main) or main.removeprefix("AX").lower() or "unknown"


def _action(name: str) -> str:
    return name.removeprefix("AX")


class MacElements(AtspiBackend):
    def __init__(self, line: AppLine) -> None:
        self._last_nodes_by_window = {}
        self._line = line
        self.sure: Callable[[], bool] = lambda: False  # an element always belongs to the window it was asked for

    def is_available(self) -> bool:
        try:
            return bool(self._line.ask("allowed").get("control"))
        except AppError:
            return False

    def capture_window_tree(self, window: dict[str, Any], max_nodes: int = 250) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
        focused: dict[str, Any] = {"index": None, "displayRole": None, "title": None, "description": None, "secondaryActions": []}
        try:
            said = self._line.ask("tree", timeout=8.0, window=_number(window), most=max_nodes)
        except AppError as exc:
            return self._empty_tree(), focused, [str(exc)]
        nodes, lines = [], []
        for index, one in enumerate(said.get("nodes") or []):
            box, value = one.get("box"), one.get("value")
            node = {
                "index": index, "displayRole": role(one), "title": one.get("name") or None, "description": None,
                "value": {"kind": "string", "preview": value, "length": one.get("length"), "truncated": one.get("length", 0) > 200} if value else None,
                "flags": one.get("flags") or [], "secondaryActions": [_action(a) for a in one.get("actions") or []],
                "frameAppKit": dict(zip(("x", "y", "width", "height"), map(float, box))) if box else None,
            }
            nodes.append(node)
            words = [w for w in (node["title"], value) if w]
            if words:
                lines.append(f"[{index}] {node['displayRole']}: {' = '.join(words)}")
            if "focused" in node["flags"]:
                focused = {key: node[key] for key in focused}
        self._last_nodes_by_window[str(window.get("windowID") or "")] = {n["index"]: AtspiNodeRef(n["index"], None, n) for n in nodes}
        return {"nodeCount": len(nodes), "truncated": bool(said.get("cut")), "renderedText": "\n".join(lines[:250]), "nodes": nodes}, focused, []

    def _brief(self, what: str, window: dict[str, Any], **details: Any) -> dict[str, Any] | None:
        try:
            said = self._line.ask(what, timeout=2.0, pid=int(window.get("pid") or 0), **details)
        except AppError:
            return None
        return said if said.get("role") else None

    def element_at(self, window: dict[str, Any], x: float, y: float) -> dict[str, str] | None:
        said = self._brief("elementAt", window, x=x, y=y)
        return {"role": role(said), "name": str(said.get("name") or "")} if said else None

    def focused_element(self, window: dict[str, Any]) -> dict[str, str] | None:
        said = self._brief("focused", window)
        return {"role": role(said), "name": str(said.get("name") or "")} if said else None

    def focus_takes_text(self, window: dict[str, Any]) -> bool | None:
        said = self._brief("focused", window)
        return bool(said.get("typing")) if said else None

    def element_frame(self, window: dict[str, Any], element_index: int) -> dict[str, float] | None:
        ref = self.get_cached_node(str(window.get("windowID") or ""), element_index)
        if ref is None:
            return None
        try:
            box = self._line.ask("frame", window=_number(window), index=element_index).get("box")
        except AppError:
            box = None
        return dict(zip(("x", "y", "width", "height"), map(float, box))) if box else ref.dto.get("frameAppKit")

    def perform_action(self, window_id: str, element_index: int, action_name: str | None = None) -> tuple[bool, str]:
        return self._change("press", window_id, element_index, action=action_name or "")

    def set_value(self, window_id: str, element_index: int, value: str) -> tuple[bool, str]:
        return self._change("set", window_id, element_index, value=value)

    def _change(self, what: str, window_id: str, index: int, **details: Any) -> tuple[bool, str]:
        try:
            said = self._line.ask(what, window=int(window_id.rsplit(":", 1)[-1]), index=index, **details)
        except AppError as exc:
            return False, str(exc)
        ok = bool(said.get("ok"))
        return ok, (f"{_action(str(said['action']))} on element {index}" if said.get("action") else f"Set element {index}") + ("." if ok else " didn't work.")


def _number(window: dict[str, Any]) -> int:
    return int(str(window.get("address") or "0x0"), 16)
