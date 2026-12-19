"""Readable steps for learned skills: each replayable action <-> one line of text.

The skill editor shows a skill's steps as plain commands ("open firefox", "switch to workspace 2")
and turns edited lines back into actions with the same fast-path parser Doji uses for typed
commands. A step is shown as text only when that text parses back to the same action; anything
else is shown as compact JSON ({"tool": ..., "args": {...}}), which is also accepted as input.
So what the user sees is always exactly what will replay.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from .heuristic_planner import command_to_replayable_action, parse_single_command
from .skill_memory import MAX_STEPS_PER_SKILL, REPLAYABLE_TOOLS

_MUSIC_TEXT = {"play": "play music", "pause": "pause music", "stop": "stop music", "playPause": "toggle music", "next": "next track", "previous": "previous track"}
_OMARCHY_TEXT = {"spotlight": "open spotlight", "menu": "open omarchy menu", "apps": "open launcher", "clipboard": "open clipboard", "theme": "open theme menu", "system": "open system menu", "lock": "lock screen", "screenshot": "take a screenshot"}


class StepError(ValueError):
    """A step line that is neither a known command nor a valid JSON action."""


def _candidates(action: dict[str, Any]) -> list[str]:
    tool = action.get("tool")
    a = action.get("args") or {}
    window = str(a.get("window") or "")
    out: list[str] = []
    if tool == "open_app":
        out.append(f"open {a.get('app', '')}")
    elif tool == "open_file":
        out.append(f'open "{a.get("path", "")}"')
    elif tool == "open_url":
        out += [f"open {a.get('url', '')}", f"open {a.get('url', '')} in this tab"]
    elif tool == "search_web":
        out += [f"search the web for {a.get('query', '')}", f"search the web for {a.get('query', '')} in this tab"]
    elif tool == "search_site":
        out += [f"search {a.get('site', '')} for {a.get('query', '')}", f"search {a.get('site', '')} for {a.get('query', '')} in this tab"]
    elif tool == "play_youtube":
        out += [f"play {a.get('query', '')} on youtube", f"play {a.get('query', '')} on youtube in this tab"]
    elif tool == "music_control":
        if a.get("action") in _MUSIC_TEXT:
            out.append(_MUSIC_TEXT[a["action"]])
    elif tool == "omarchy_action":
        if a.get("action") in _OMARCHY_TEXT:
            out.append(_OMARCHY_TEXT[a["action"]])
    elif tool == "volume_control":
        act, amt = a.get("action"), a.get("amount", 5)
        if act == "set":
            out.append(f"set volume to {amt}")
        elif act in ("up", "down"):
            out += [f"volume {act} by {amt}", f"volume {act}"]
        elif act in ("mute", "unmute"):
            out.append(str(act))
        elif act == "get":
            out.append("what is the volume")
    elif tool == "switch_workspace":
        out.append(f"switch to workspace {a.get('workspace', '')}")
    elif tool == "move_to_workspace":
        follow = " and follow" if a.get("follow") else ""
        out.append(f"move {window} to workspace {a.get('workspace', '')}{follow}")
    elif tool == "close_window":
        out.append(f"close {window}")
    elif tool == "toggle_fullscreen":
        out += [f"fullscreen {window}".strip(), f"maximize {window}".strip()]
    elif tool == "highlight_window":
        out.append(f"focus {window}")
    elif tool == "fetch_window":
        out.append(f"fetch {window}")
    elif tool == "press_key":
        out.append(f"press {a.get('key', '')} in {window}" if window else f"press {a.get('key', '')}")
    elif tool == "scroll":
        out.append(f"scroll {a.get('direction', 'down')} in {window}" if window else f"scroll {a.get('direction', 'down')}")
    elif tool in ("type_text", "clear_and_type", "type_in_terminal"):
        text, submit = f'"{a.get("text", "")}"', " and press Return" if a.get("submit") else ""
        if tool == "clear_and_type":
            out.append(f"replace the text{f' in {window}' if window else ''} with {text}{submit}")
        else:
            into = " in a terminal" if tool == "type_in_terminal" else f" into {window}" if window else ""
            out.append(f"type {text}{into}{submit}")
    elif tool == "find_in_app":
        out.append(f'find "{a.get("query", "")}"{f" in {window}" if window else ""}')
    elif tool == "set_clipboard":
        out.append(f'copy "{a.get("text", "")}"')
    elif tool == "drag":
        out.append(f"move {window} to {_number(a.get('toX'))}, {_number(a.get('toY'))}")
    elif tool == "resize":
        out.append(f"resize {window} to {_number(a.get('width'))} x {_number(a.get('height'))}")
    elif tool == "set_window_frame":
        out.append(f"set frame {window} " + " ".join(_number(a.get(k)) for k in ("x", "y", "width", "height")))
    return out


def _number(value: Any) -> str:
    return f"{value:g}" if isinstance(value, (int, float)) else str(value or 0)


def _loose(value: Any) -> Any:
    """Compare args loosely: a learned 12 and a parsed "12" are the same workspace."""
    if isinstance(value, dict):
        return {k: _loose(v) for k, v in value.items() if v not in (None, "", False)}
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    return str(value).strip().lower() if isinstance(value, str) else value


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return a.get("tool") == b.get("tool") and _loose(a.get("args") or {}) == _loose(b.get("args") or {})


def _parse_command(line: str) -> dict[str, Any] | None:
    cmd = parse_single_command(line)
    return command_to_replayable_action(cmd) if cmd is not None else None


def action_to_line(action: dict[str, Any], parse: Callable[[str], dict[str, Any] | None] = _parse_command) -> str:
    for text in _candidates(action):
        parsed = parse(text)
        if parsed is not None and _same(parsed, action):
            return text
    return json.dumps({"tool": action.get("tool"), "args": action.get("args") or {}}, ensure_ascii=False, separators=(", ", ": "))


def describe(action: dict[str, Any]) -> str:
    """The step in words, to read. Unlike action_to_line, what it says may not work as a command."""
    line = action_to_line(action)
    if not line.startswith("{"):
        return line
    if words := next(iter(_candidates(action)), ""):
        return " ".join(words.split())
    tool, args = str(action.get("tool") or "step"), action.get("args") or {}
    detail = ", ".join(str(v) for v in args.values() if v not in (None, "", False, True))
    return f"{tool.replace('_', ' ')}{': ' + detail if detail else ''}"


def line_to_action(line: str) -> dict[str, Any]:
    text = line.strip()
    if not text:
        raise StepError("Empty step.")
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise StepError(f"Bad JSON step: {exc}") from None
        if not isinstance(data, dict) or not isinstance(data.get("tool"), str):
            raise StepError('A JSON step needs {"tool": "...", "args": {...}}.')
        if data["tool"] not in REPLAYABLE_TOOLS:
            raise StepError(f"'{data['tool']}' can't be replayed by a skill.")
        args = data.get("args") or {}
        if not isinstance(args, dict):
            raise StepError("A JSON step's args must be an object.")
        return {"tool": data["tool"], "args": args}
    action = _parse_command(text)
    if action is None:
        raise StepError(f'Doji can\'t do "{text}" without the agent. Use simple commands, like "open firefox", "switch to workspace 2" or "press Return".')
    return action


def lines_to_actions(lines: list[str] | str) -> list[dict[str, Any]]:
    if isinstance(lines, str):
        lines = lines.splitlines()
    clean = [ln for ln in (str(x).strip() for x in lines) if ln and not ln.startswith("#")]
    if not clean:
        raise StepError("A skill needs at least one step.")
    if len(clean) > MAX_STEPS_PER_SKILL:
        raise StepError(f"A skill can have at most {MAX_STEPS_PER_SKILL} steps.")
    actions = []
    for i, ln in enumerate(clean, start=1):
        try:
            actions.append(line_to_action(ln))
        except StepError as exc:
            raise StepError(f"Step {i}: {exc}") from None
    return actions
