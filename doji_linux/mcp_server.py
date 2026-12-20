"""Stdio Model Context Protocol (MCP) server exposing Doji's Linux desktop tools to coding agents."""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .branding import APP_NAME, CONTRACT_VERSION, IS_MAC, runtime_manifest_path

TOOLS: list[dict[str, Any]] = [
    {
        "name": "ask_user",
        "description": (
            "Ask the user for a yes before you send or post something, buy or pay, delete for good, or turn the computer off. "
            "Doji shows the question on screen and waits. After a yes, do exactly that next. After a no, don't do it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "A yes-or-no question that starts with the verb and names what and to whom: \"Send this reply to Ana?\""},
                "detail": {"type": "string", "description": "The exact message, command or item, when the question doesn't hold it all"},
            },
            "required": ["question"],
        },
    },
    {
        "name": "observe_desktop",
        "description": "Inspect open Hyprland apps, frontmost windows, mouse position, and the active window (screenshot image attached + AT-SPI2 element list). Use when the screen may have changed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "selectedWindow": {"type": "string", "description": "Optional windowID hint"},
                "maxNodes": {"type": "integer", "default": 500},
                "imageMode": {"type": "string", "enum": ["path", "base64", "omit"], "default": "path"},
            },
        },
    },
    {
        "name": "list_apps",
        "description": "List running applications on Hyprland.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_windows",
        "description": "List Hyprland windows matching an app class, name, or title query.",
        "inputSchema": {
            "type": "object",
            "properties": {"app": {"type": "string", "description": "App name, class, or empty for all windows"}},
        },
    },
    {
        "name": "open_app",
        "description": "Focus an already-running window or launch a Linux application by name or .desktop ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"app": {"type": "string"}},
            "required": ["app"],
        },
    },
    {
        "name": "get_window_state",
        "description": "Screenshot (attached as an image) + AT-SPI2 element list for one window. Element lines look like `[12] push button: Save`; pass 12 as elementIndex to click/type/set_value. Call again after actions to verify.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "maxNodes": {"type": "integer", "default": 500},
                "imageMode": {"type": "string", "enum": ["path", "base64", "omit"], "default": "path"},
            },
            "required": ["window"],
        },
    },
    {
        "name": "highlight_window",
        "description": "Focus a window and glide the blue Doji cursor to its titlebar.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "holdSeconds": {"type": "number", "default": 1.2},
            },
            "required": ["window"],
        },
    },
    {
        "name": "point_at",
        "description": (
            "Show the user where something is: Doji draws an outline around it, with your words next to it, and waits until the user "
            "has done the step. It never clicks or types. For \"how do I\" and \"where is\"."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What the user does there, in at most eight words: \"Click Extensions\""},
                "window": {"type": "string", "description": "The window it is in"},
                "elementIndex": {"type": "integer", "description": "From get_window_state; the best way to say where"},
                "x": {"type": "number", "description": "Without elementIndex: the middle, in pixels on the latest screenshot of the window"},
                "y": {"type": "number"},
                "width": {"type": "number", "description": "How wide the thing is, in the same pixels"},
                "height": {"type": "number"},
                "wait": {"type": "boolean", "default": True, "description": "false: only show it, don't wait for the user to do it"},
            },
            "required": ["text"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "your_turn",
        "description": (
            "In a game against the user: give them the turn and wait until they have moved. Call it right after your own move, "
            "then take a new screenshot. It never clicks or types."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "clicks": {"type": "integer", "default": 2, "description": "How many clicks one move takes in this game: chess 2, tic-tac-toe 1"},
                "window": {"type": "string", "description": "The window with the board"},
                "x": {"type": "number", "description": "The middle of the board, in pixels on the latest screenshot of the window"},
                "y": {"type": "number"},
                "width": {"type": "number", "description": "How wide the board is, in the same pixels"},
                "height": {"type": "number"},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "fetch_window",
        "description": "Float and move a target window to the user's current pointer position.",
        "inputSchema": {
            "type": "object",
            "properties": {"window": {"type": "string"}},
            "required": ["window"],
        },
    },
    {
        "name": "click",
        "description": "Click inside a window: prefer elementIndex from get_window_state; otherwise x/y in pixels measured on the most recent screenshot of that window (Doji rescales to the real window). Requires ydotool for pointer clicks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "elementIndex": {"type": "integer"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "clickCount": {"type": "integer", "default": 1},
                "mouseButton": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            },
            "required": ["window"],
        },
    },
    {
        "name": "scroll",
        "description": "Scroll up, down, left, or right in a target window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"], "default": "down"},
                "pages": {"type": "integer", "default": 1},
            },
            "required": ["window"],
        },
    },
    {
        "name": "type_text",
        "description": "Focus a window (and optional AT-SPI2 element) and type text into it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "text": {"type": "string"},
                "elementIndex": {"type": "integer"},
                "submit": {"type": "boolean", "default": False, "description": "Press Return afterwards"},
            },
            "required": ["window", "text"],
        },
    },
    {
        "name": "press_key",
        "description": "Press a key or chord (e.g. ctrl+l, ctrl+f, return, Escape) in a target window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "key": {"type": "string"},
            },
            "required": ["window", "key"],
        },
    },
    {
        "name": "set_value",
        "description": "Directly set the text or numeric value of an AT-SPI2 element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "elementIndex": {"type": "integer"},
                "value": {"type": "string"},
            },
            "required": ["window", "elementIndex", "value"],
        },
    },
    {
        "name": "perform_secondary_action",
        "description": "Invoke a named AT-SPI2 action on an element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "elementIndex": {"type": "integer"},
                "action": {"type": "string"},
            },
            "required": ["window", "elementIndex", "action"],
        },
    },
    {
        "name": "move_mouse",
        "description": "Smoothly move/hover the real mouse pointer to an element or screenshot (x, y) inside a window (or global screen x/y when window is omitted). Useful for hover menus and tooltips.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string", "description": "Optional windowID; omit for global screen coordinates"},
                "elementIndex": {"type": "integer"},
                "x": {"type": "number"},
                "y": {"type": "number"},
            },
        },
    },
    {
        "name": "pointer_drag",
        "description": "Real end-user mouse drag (press button, smoothly glide from start to end, release). Use for sliders, text selection, drag-and-drop, canvas drawing, or scrollbars. Coordinates are screenshot pixels when window is given, or global pixels when omitted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string", "description": "Optional windowID; omit for global screen coordinates"},
                "fromX": {"type": "number"},
                "fromY": {"type": "number"},
                "toX": {"type": "number"},
                "toY": {"type": "number"},
                "fromElementIndex": {"type": "integer"},
                "toElementIndex": {"type": "integer"},
                "mouseButton": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "durationMs": {"type": "integer", "default": 340},
            },
        },
    },
    {
        "name": "mouse_down",
        "description": "Glide to a point (optional) and press and hold a mouse button. Always pair with mouse_up.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "elementIndex": {"type": "integer"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "mouseButton": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            },
        },
    },
    {
        "name": "mouse_up",
        "description": "Release a held mouse button, optionally after gliding to (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "mouseButton": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            },
        },
    },
    {
        "name": "wait",
        "description": "Wait briefly (0.05 to 15 seconds) for a page load, animation, or app launch to settle.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "seconds": {"type": "number", "default": 1.0},
            },
        },
    },
    {
        "name": "drag",
        "description": "Reposition a Hyprland window to global coordinates (toX, toY). For real mouse drag-and-drop inside apps, use pointer_drag instead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "toX": {"type": "number"},
                "toY": {"type": "number"},
            },
            "required": ["window", "toX", "toY"],
        },
    },
    {
        "name": "resize",
        "description": "Resize a Hyprland window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "handle": {"type": "string", "default": "bottomRight"},
                "toX": {"type": "number"},
                "toY": {"type": "number"},
            },
            "required": ["window", "toX", "toY"],
        },
    },
    {
        "name": "set_window_frame",
        "description": "Move and resize a Hyprland window in one call.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "width": {"type": "number"},
                "height": {"type": "number"},
            },
            "required": ["window", "x", "y", "width", "height"],
        },
    },
    {
        "name": "music_control",
        "description": "Control media playback via D-Bus MPRIS2 (play, pause, playPause, next, previous).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["play", "pause", "playPause", "next", "previous", "stop"]},
                "appHint": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "open_url",
        "description": "Open a website or URL in a new browser tab. newTab=false replaces the page in the current tab: only for a tab you opened yourself.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "browser": {"type": "string"},
                "newTab": {"type": "boolean", "default": True},
            },
            "required": ["url"],
        },
    },
    {
        "name": "search_web",
        "description": "Run a Google web search in a new browser tab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "browser": {"type": "string"},
                "newTab": {"type": "boolean", "default": True},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_site",
        "description": "Search inside YouTube, GitHub, Reddit, or any site, in a new browser tab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "site": {"type": "string"},
                "query": {"type": "string"},
                "browser": {"type": "string"},
                "newTab": {"type": "boolean", "default": True},
            },
            "required": ["site", "query"],
        },
    },
    {
        "name": "play_youtube",
        "description": "Resolve and immediately play the top YouTube video for a query (much faster than searching and clicking).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "browser": {"type": "string"},
                "newTab": {"type": "boolean", "default": True},
            },
            "required": ["query"],
        },
    },
    {
        "name": "omarchy_action",
        "description": "Trigger an Omarchy desktop menu or action (spotlight, menu, apps, clipboard, theme, system, lock, screenshot).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["spotlight", "menu", "apps", "clipboard", "theme", "system", "lock", "screenshot"]},
            },
            "required": ["action"],
        },
    },
    {
        "name": "clear_and_type",
        "description": "Select all, clear, type text, and optionally press Return in a window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "text": {"type": "string"},
                "elementIndex": {"type": "integer"},
                "submit": {"type": "boolean", "default": False},
            },
            "required": ["window", "text"],
        },
    },
    {
        "name": "find_in_app",
        "description": "Open find (Ctrl+F) and type a search query in a target window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "query": {"type": "string"},
            },
            "required": ["window", "query"],
        },
    },
    {
        "name": "close_window",
        "description": "Close a window (like clicking its X).",
        "inputSchema": {"type": "object", "properties": {"window": {"type": "string"}}, "required": ["window"]},
    },
    {
        "name": "toggle_fullscreen",
        "description": "Toggle maximized (default) or true fullscreen for a window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "mode": {"type": "string", "enum": ["maximized", "fullscreen"], "default": "maximized"},
            },
            "required": ["window"],
        },
    },
    {
        "name": "switch_workspace",
        "description": "Switch to a Hyprland workspace (number, name, or relative like m+1 / m-1).",
        "inputSchema": {"type": "object", "properties": {"workspace": {"type": "string"}}, "required": ["workspace"]},
    },
    {
        "name": "move_to_workspace",
        "description": "Move a window to another workspace; follow=true also switches there.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string"},
                "workspace": {"type": "string"},
                "follow": {"type": "boolean", "default": False},
            },
            "required": ["window", "workspace"],
        },
    },
    {
        "name": "get_clipboard",
        "description": "Read the current text clipboard.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "set_clipboard",
        "description": "Put text on the clipboard (then press_key ctrl+v to paste long text fast).",
        "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    },
    {
        "name": "volume_control",
        "description": "System volume via PipeWire: get, up, down, set (amount=percent), mute, unmute, toggle_mute.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "up", "down", "set", "mute", "unmute", "toggle_mute"]},
                "amount": {"type": "integer", "default": 5},
            },
            "required": ["action"],
        },
    },
    {
        "name": "screenshot_screen",
        "description": "Screenshot a whole monitor (default: focused one), attached as an image. Observation only; to click, use get_window_state on the target window.",
        "inputSchema": {"type": "object", "properties": {"monitor": {"type": "string", "description": "Monitor name, e.g. DP-2"}}},
    },
    {
        "name": "type_in_terminal",
        "description": "Focus or launch a terminal window and type a command.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "submit": {"type": "boolean", "default": False},
            },
            "required": ["text"],
        },
    },
    {
        "name": "watch_start",
        "description": "Start watching the active or named window/course, capturing changed slides (with local OCR) and local Whisper desktop audio into a Markdown notes file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "string", "description": "Optional window ID, app name, or title."},
                "outputPath": {"type": "string", "description": "Optional Markdown output path (default: ~/Notes/<date>-<title>.md)."},
                "title": {"type": "string", "description": "Optional course/session title."},
                "slidesOnly": {"type": "boolean", "default": False, "description": "Skip audio transcription for low-power mode."},
            },
        },
    },
    {
        "name": "watch_status",
        "description": "Read the active course watch status, notes file path, slide/transcript counts, and live rolling transcript + slide OCR context.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "maxChars": {"type": "integer", "default": 4000, "description": "Maximum characters of live transcript + slide OCR context to return."},
            },
        },
    },
    {
        "name": "watch_stop",
        "description": "Stop watching, flush the final audio chunk, and synthesize structured Markdown course notes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

TOOL_TO_PATH: dict[str, str] = {
    "ask_user": "/v1/ask_user",
    "observe_desktop": "/v1/observe_desktop",
    "list_apps": "/v1/list_apps",
    "list_windows": "/v1/list_windows",
    "open_app": "/v1/open_app",
    "get_window_state": "/v1/get_window_state",
    "highlight_window": "/v1/highlight_window",
    "point_at": "/v1/point_at",
    "your_turn": "/v1/your_turn",
    "fetch_window": "/v1/fetch_window",
    "click": "/v1/click",
    "move_mouse": "/v1/move_mouse",
    "pointer_drag": "/v1/pointer_drag",
    "mouse_down": "/v1/mouse_down",
    "mouse_up": "/v1/mouse_up",
    "wait": "/v1/wait",
    "scroll": "/v1/scroll",
    "type_text": "/v1/type_text",
    "press_key": "/v1/press_key",
    "set_value": "/v1/set_value",
    "perform_secondary_action": "/v1/perform_secondary_action",
    "drag": "/v1/drag",
    "resize": "/v1/resize",
    "set_window_frame": "/v1/set_window_frame",
    "music_control": "/v1/music_control",
    "open_url": "/v1/open_url",
    "search_web": "/v1/search_web",
    "search_site": "/v1/search_site",
    "play_youtube": "/v1/play_youtube",
    "clear_and_type": "/v1/clear_and_type",
    "find_in_app": "/v1/find_in_app",
    "type_in_terminal": "/v1/type_in_terminal",
    "close_window": "/v1/close_window",
    "toggle_fullscreen": "/v1/toggle_fullscreen",
    "switch_workspace": "/v1/switch_workspace",
    "move_to_workspace": "/v1/move_to_workspace",
    "get_clipboard": "/v1/get_clipboard",
    "set_clipboard": "/v1/set_clipboard",
    "volume_control": "/v1/volume_control",
    "screenshot_screen": "/v1/screenshot_screen",
    "omarchy_action": "/v1/omarchy_action",
    "watch_start": "/v1/watch/start",
    "watch_status": "/v1/watch/status",
    "watch_stop": "/v1/watch/stop",
}

# These need Omarchy, or workspaces, which macOS lets no app touch.
NOT_ON_A_MAC = {"omarchy_action", "switch_workspace", "move_to_workspace", "fetch_window"}


def tools_here() -> list[dict[str, Any]]:
    if not IS_MAC:
        return TOOLS
    said = json.dumps([t for t in TOOLS if t["name"] not in NOT_ON_A_MAC])
    return json.loads(said.replace("AT-SPI2 ", "").replace("on Hyprland", "").replace("Hyprland ", ""))


# Tools whose screenshot should be attached to the MCP result as an image content block.
IMAGE_TOOLS = {"observe_desktop", "get_window_state", "screenshot_screen"}
MAX_TREE_TEXT = 6000
_DROP_KEYS = {"contractVersion", "backgroundSafety", "performance", "debug", "menuPresentation", "selectionSummary", "rawRetinaCapture", "cursor", "requestedTarget"}


def _compact_window(win: Any) -> Any:
    if not isinstance(win, dict):
        return win
    keep = ("windowID", "title", "bundleID", "frameAppKit", "workspace", "isFocused", "floating")
    return {k: win[k] for k in keep if k in win}


def _compact_screenshot(shot: Any) -> Any:
    if not isinstance(shot, dict):
        return shot
    img = shot.get("image") if isinstance(shot.get("image"), dict) else shot
    out = {
        "status": shot.get("status"),
        "imagePath": img.get("imagePath"),
        "pixelWidth": img.get("pixelWidth"),
        "pixelHeight": img.get("pixelHeight"),
    }
    if shot.get("captureError"):
        out["captureError"] = shot["captureError"]
    return {k: v for k, v in out.items() if v is not None}


def compact_result(name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Strip bulky/internal fields so tool results cost far fewer model tokens."""
    if not isinstance(result, dict):
        return result
    out: dict[str, Any] = {}
    for key, value in result.items():
        if key in _DROP_KEYS or value is None:
            continue
        if key == "window":
            out[key] = _compact_window(value)
        elif key == "screenshot":
            out[key] = _compact_screenshot(value)
        elif key == "tree" and isinstance(value, dict):
            text = str(value.get("renderedText") or value.get("renderedTextPreview") or "")
            out["elements"] = text[:MAX_TREE_TEXT] or "(no AT-SPI2 elements exposed; use screenshot pixel coordinates)"
            if value.get("truncated") or len(text) > MAX_TREE_TEXT:
                out["elementsTruncated"] = True
        elif key == "frontmostWindows" and isinstance(value, list):
            out[key] = [_compact_window(w) for w in value[:8]]
        elif key == "runningApps" and isinstance(value, list):
            out[key] = [a.get("name") for a in value[:16] if isinstance(a, dict)]
        elif key == "windows" and isinstance(value, list):
            out[key] = [_compact_window(w) for w in value[:20]]
        elif key == "observedWindow" and isinstance(value, dict):
            out[key] = compact_result(name, value)
        elif key == "focusedElement" and isinstance(value, dict):
            if value.get("index") is not None:
                out[key] = {k: v for k, v in value.items() if v}
        elif key in ("notes", "warnings") and isinstance(value, list):
            if value:
                out[key] = value[:4]
        else:
            out[key] = value
    return out


def _find_image_path(result: dict[str, Any]) -> str | None:
    for holder in (result, result.get("observedWindow") or {}):
        shot = holder.get("screenshot") if isinstance(holder, dict) else None
        if isinstance(shot, dict):
            img = shot.get("image") if isinstance(shot.get("image"), dict) else shot
            path = img.get("imagePath") if isinstance(img, dict) else None
            if path:
                return str(path)
    return None


def build_tool_content(name: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    """MCP content blocks: compact JSON text, plus the screenshot as an image for vision-capable agents."""
    content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(compact_result(name, result), ensure_ascii=False)}]
    if name in IMAGE_TOOLS and os.environ.get("DOJI_MCP_ATTACH_IMAGES", "1") != "0":
        path = _find_image_path(result)
        if path and Path(path).is_file():
            try:
                data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
                mime = "image/jpeg" if path.lower().endswith((".jpg", ".jpeg")) else "image/png"
                content.append({"type": "image", "data": data, "mimeType": mime})
            except OSError:
                pass
    return content


def resolve_base_url() -> str:
    env_url = os.environ.get("DOJI_BASE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    manifest = runtime_manifest_path()
    if manifest.exists():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        url = str(data.get("baseURL") or "").strip()
        if url:
            return url.rstrip("/")
    raise RuntimeError(f"Doji daemon baseURL not found (checked DOJI_BASE_URL and {manifest}).")


def resolve_api_token() -> str:
    env_token = os.environ.get("DOJI_API_TOKEN", "").strip()
    if env_token:
        return env_token
    manifest = runtime_manifest_path()
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            return str(data.get("token") or "").strip()
        except (OSError, ValueError):
            return ""
    return ""


def call_doji_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    path = TOOL_TO_PATH.get(name)
    if not path:
        raise ValueError(f"Unknown Doji MCP tool: {name}")
    payload = dict(arguments or {})
    cursor_id = os.environ.get("DOJI_CURSOR_ID", "").strip()
    if cursor_id and "cursor" not in payload:
        payload["cursor"] = {"id": cursor_id, "name": APP_NAME}
    base_url = resolve_base_url()
    headers = {"Content-Type": "application/json"}
    if token := resolve_api_token():
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        # Longer than an action may wait for the user (run_gate.REMOTE_WAIT_SECONDS).
        with urllib.request.urlopen(req, timeout=75.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Doji HTTP {exc.code} on {path}: {body}") from exc


def handle_rpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "doji-desktop-bridge", "version": CONTRACT_VERSION},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools_here()}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        try:
            result = call_doji_tool(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": build_tool_content(tool_name, result),
                    "isError": not bool(result.get("ok", True)),
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                    "isError": True,
                },
            }

    if msg_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> None:
    """Run MCP server supporting both newline-delimited JSON and Content-Length framed stdio."""
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer

    def _write(obj: dict[str, Any], use_content_length: bool) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        if use_content_length:
            header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            stdout.write(header + body)
        else:
            stdout.write(body + b"\n")
        stdout.flush()

    while True:
        line = stdin.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue

        use_cl = False
        if stripped.lower().startswith(b"content-length:"):
            use_cl = True
            length = int(stripped.split(b":", 1)[1].strip())
            # Consume remaining headers until blank line
            while True:
                h = stdin.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break
            raw = stdin.read(length)
        else:
            raw = stripped

        try:
            msg = json.loads(raw.decode("utf-8"))
        except Exception:
            continue
        reply = handle_rpc_message(msg)
        if reply is not None:
            _write(reply, use_content_length=use_cl)


if __name__ == "__main__":
    serve_stdio()
