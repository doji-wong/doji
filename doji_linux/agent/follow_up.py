"""Context-aware follow-up action suggestions ('Want a next move?') for Linux & Cowork runs."""

from __future__ import annotations

from typing import Any


def suggest_follow_ups(
    prompt: str,
    response: dict[str, Any],
    frontmost_app: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    if not response.get("ok") or response.get("status") != "completed":
        return []
    steps = response.get("steps") or []
    if len(steps) <= 1:
        return []

    low_prompt = (prompt or "").lower()
    tools = {str(s.get("tool") or "").lower() for s in steps}
    app_name = (frontmost_app or {}).get("name") or "the current window"
    target_desc = f"the current {app_name} window"

    actions: list[dict[str, str]] = []

    def add(title: str, next_prompt: str, symbol: str) -> None:
        if any(a["title"] == title for a in actions):
            return
        actions.append({"title": title, "prompt": next_prompt, "symbolName": symbol})

    add("Suggest next steps", f"Look at {target_desc} and suggest the best next actions.", "sparkles")

    is_browser = any(k in (app_name or "").lower() for k in ("edge", "chrome", "firefox", "chromium", "brave")) or any(
        t in tools for t in ("search_web", "open_url", "search_site")
    )
    is_music = "music_control" in tools or any(k in low_prompt for k in ("music", "spotify", "track", "song"))
    is_workspace = any(t in tools for t in ("bash", "edit", "write", "read", "grep", "glob"))

    if is_workspace:
        add("Summarize changes", "Summarize what you changed in my workspace and verify nothing is broken.", "checkmark")
        add("Review diff", "Show me a short summary of modified files and next tasks.", "doc")
    elif is_browser:
        add("Summarize page", f"Read and summarize {target_desc}.", "doc")
        add("Scroll down", f"Scroll down in {target_desc}.", "arrow-down")
    elif is_music:
        add("Pause", "Pause music", "pause")
        add("Next track", "Skip to the next track", "forward")
    else:
        add("Read screen", f"Read {target_desc} and summarize what changed.", "eye")
        add("Highlight target", f"Highlight {app_name}", "scope")

    return actions[:4]
