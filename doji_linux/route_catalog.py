"""Self-documenting API route registry and guide for Doji Linux."""

from __future__ import annotations

from typing import Any

from .branding import CONTRACT_VERSION

API_GUIDE: dict[str, Any] = {
    "summary": (
        "Doji lets a coding agent use this Omarchy (Hyprland) desktop. "
        "It exposes Hyprland windows, grim screenshots, AT-SPI2 elements, Wayland input, and a live blue cursor overlay."
    ),
    "flow": [
        "1. GET /v1/bootstrap to verify Hyprland, grim, typing, clicking, AT-SPI2, and installed coding agents.",
        "2. GET /v1/routes for the self-documenting endpoint catalog.",
        "3. POST /v1/agent/run for a request in plain words.",
        "4. Or drive desktop primitives directly: /v1/list_apps -> /v1/list_windows -> /v1/get_window_state -> action routes.",
    ],
    "concepts": [
        {
            "name": "Agent",
            "description": (
                "Doji invokes your installed coding agent CLI (claude, agy, codex, or opencode) with Doji's stdio MCP "
                "server attached, so one assistant can both edit workspace files / run commands and operate desktop windows."
            ),
        },
        {
            "name": "windowID",
            "description": "Stable Hyprland-derived window identifier (hypr:<class>:<pid>:<stableId>) returned by /v1/list_windows.",
        },
        {
            "name": "Cursor Overlay",
            "description": "Every desktop action and agent step broadcasts SSE events on GET /v1/cursor/events for the Quickshell overlay.",
        },
    ],
    "responseReading": [
        "Check ok=true and summary for high-level outcomes.",
        "In get_window_state, prefer screenshots as visual ground truth and AT-SPI2 nodes when exposed.",
    ],
    "troubleshooting": [
        "Doji types and clicks through the compositor. If clicks fail, run ./script/setup_linux.sh --install-optional to add ydotool as a fallback.",
        "If AT-SPI2 trees are empty, enable toolkit-accessibility via gsettings or use screenshot coordinates.",
    ],
}

ROUTE_SPECS: list[dict[str, Any]] = [
    {"id": "health", "method": "GET", "path": "/health", "category": "system", "summary": "Health probe for the local loopback runtime."},
    {"id": "bootstrap", "method": "GET", "path": "/v1/bootstrap", "category": "system", "summary": "Connection, Linux capability checks, and route discovery."},
    {"id": "routes", "method": "GET", "path": "/v1/routes", "category": "system", "summary": "Self-documenting route catalog."},
    {"id": "setup", "method": "GET", "path": "/v1/setup", "category": "system", "summary": "What Doji needs on this computer, whether it is there, and the command that fixes it when it isn't."},
    {"id": "cursor_events", "method": "GET", "path": "/v1/cursor/events", "category": "overlay", "summary": "SSE stream of animated Doji cursor and status events. The Omarchy shell adds ?loaded=<seconds>, since when it runs."},
    {"id": "agent_availability", "method": "GET", "path": "/v1/agent/availability", "category": "agent", "summary": "Report installed coding agents, instant executor, and optional API readiness."},
    {"id": "agent_settings", "method": "GET", "path": "/v1/agent/settings", "category": "agent", "summary": "Read Doji's settings."},
    {"id": "update_agent_settings", "method": "POST", "path": "/v1/agent/settings", "category": "agent", "summary": "Change Doji's settings."},
    {"id": "agent_run", "method": "POST", "path": "/v1/agent/run", "category": "agent", "summary": "Run a request: a built-in command, a learned skill, or work for the agent."},
    {"id": "agent_ask", "method": "POST", "path": "/v1/agent/ask", "category": "agent", "summary": "Stream a conversational or screen-aware answer (SSE) for the card under Doji's mark."},
    {"id": "agent_warm", "method": "POST", "path": "/v1/agent/warm", "category": "agent", "summary": "Get the fast engine ready before a request arrives."},
    {"id": "agent_cancel", "method": "POST", "path": "/v1/agent/cancel", "category": "agent", "summary": "Stop everything Doji is doing, or one run by its runId."},
    {"id": "agent_pause", "method": "POST", "path": "/v1/agent/pause", "category": "agent", "summary": "Hold Doji's next action until resume or cancel."},
    {"id": "agent_resume", "method": "POST", "path": "/v1/agent/resume", "category": "agent", "summary": "Let a paused run go on."},
    {"id": "agent_next", "method": "POST", "path": "/v1/agent/next", "category": "agent", "summary": "Let a guide go on to its next step without the user doing this one."},
    {"id": "companion", "method": "POST", "path": "/v1/companion", "category": "state", "summary": "The shell reports where Doji's pill is ({boxes: [{x, y, width, height}], aside}), so clicks can reach what is under it. With behind ({x, y, width, height} of the screen), says if it is light or dark there."},
    {"id": "agent_answer", "method": "POST", "path": "/v1/agent/answer", "category": "agent", "summary": "The user's answer to the question Doji waits for: {id, yes}. Only for the user's own windows, never for agents."},
    {"id": "ask_user", "method": "POST", "path": "/v1/ask_user", "category": "agent", "summary": "Ask the user for a yes: {question, detail?}. Waits up to 45 s; ask the same again to go on waiting."},
    {"id": "check_command", "method": "POST", "path": "/v1/check_command", "category": "agent", "summary": "May a coding agent run this shell command itself: {command, folder?}. Asks the user when needed."},
    {"id": "agent_hold", "method": "POST", "path": "/v1/agent/hold", "category": "agent", "summary": "{on: true} while Doji's own text field has the keyboard, so nothing is typed into it."},
    {"id": "agent_state", "method": "GET", "path": "/v1/agent/state", "category": "agent", "summary": "Whether Doji is idle, working, showing a step, asking or paused, with the open question or the reason."},
    {"id": "agent_sessions", "method": "GET", "path": "/v1/agent/sessions", "category": "agent", "summary": "Recent runs and the active conversation."},
    {"id": "agent_usage", "method": "GET", "path": "/v1/agent/usage", "category": "agent", "summary": "Token usage per coding agent (today, 7 days, 30 days, all time)."},
    {"id": "agent_usage_refresh", "method": "POST", "path": "/v1/agent/usage/refresh", "category": "agent", "summary": "Token usage, after reading how much of each plan is used now."},
    {"id": "agent_usage_reset", "method": "POST", "path": "/v1/agent/usage/reset", "category": "agent", "summary": "Clear the token usage ledger."},
    {"id": "agent_plans", "method": "GET", "path": "/v1/agent/plans", "category": "agent", "summary": "Plans waiting for confirmation (runs sent with preview: true whose steps are known in advance)."},
    {"id": "agent_plans_run", "method": "POST", "path": "/v1/agent/plans/run", "category": "agent", "summary": "Run a previewed plan: {planId?} (default: the latest waiting plan)."},
    {"id": "agent_plans_cancel", "method": "POST", "path": "/v1/agent/plans/cancel", "category": "agent", "summary": "Discard a previewed plan without acting: {planId?}."},
    {"id": "agent_actions", "method": "GET", "path": "/v1/agent/actions", "category": "agent", "summary": "Recent desktop actions grouped by run, with what each changed and whether it can be undone."},
    {"id": "agent_actions_undo", "method": "POST", "path": "/v1/agent/actions/undo", "category": "agent", "summary": "Undo a run's reversible desktop actions: {groupId?} (default: the latest run with something to undo)."},
    {"id": "agent_actions_clear", "method": "POST", "path": "/v1/agent/actions/clear", "category": "agent", "summary": "Clear the desktop action history."},
    {"id": "context_capture", "method": "POST", "path": "/v1/context/capture", "category": "agent", "summary": "Capture the focused window, its screenshot and text, and the selected text for an 'ask about this' question. Returns a context id to pass as contextId to /v1/agent/run or /v1/agent/ask."},
    {"id": "context_drop_selection", "method": "POST", "path": "/v1/context/drop_selection", "category": "agent", "summary": "Forget the selected text of a captured context (keeps the window and screenshot)."},
    {"id": "agent_skills_create", "method": "POST", "path": "/v1/agent/skills/create", "category": "agent", "summary": "Create a skill: {trigger, steps: [\"open firefox\", \"switch to workspace 2\"]} (one command or JSON action per step)."},
    {"id": "agent_skills_update", "method": "POST", "path": "/v1/agent/skills/update", "category": "agent", "summary": "Edit a skill: {id, trigger?, steps?, pinned?}."},
    {"id": "agent_skills_run", "method": "POST", "path": "/v1/agent/skills/run", "category": "agent", "summary": "Replay a learned skill now by id."},
    {"id": "agent_skills_export", "method": "POST", "path": "/v1/agent/skills/export", "category": "agent", "summary": "Export skills as a portable doji-skills JSON pack to {path} (default ~/Downloads)."},
    {"id": "agent_skills_import", "method": "POST", "path": "/v1/agent/skills/import", "category": "agent", "summary": "Import a doji-skills pack from {path} or {data}; skills that type or press keys need allowRisky after review."},
    {"id": "agent_automations", "method": "GET", "path": "/v1/agent/automations", "category": "agent", "summary": "List automations (scheduled or event-triggered prompts) and whether they are paused."},
    {"id": "agent_automations_create", "method": "POST", "path": "/v1/agent/automations/create", "category": "agent", "summary": "Create an automation: {prompt, trigger: {type: schedule|every|window_open|file_added, ...}, budget: local_only|allow_llm}, or {text: \"every weekday at 9am open my mail\"}."},
    {"id": "agent_automations_delete", "method": "POST", "path": "/v1/agent/automations/delete", "category": "agent", "summary": "Delete an automation by id."},
    {"id": "agent_automations_toggle", "method": "POST", "path": "/v1/agent/automations/toggle", "category": "agent", "summary": "Enable or disable an automation by id (optional enabled flag)."},
    {"id": "agent_automations_agent", "method": "POST", "path": "/v1/agent/automations/agent", "category": "agent", "summary": "Whether an automation may use the agent: {id, allowed}."},
    {"id": "agent_automations_run", "method": "POST", "path": "/v1/agent/automations/run", "category": "agent", "summary": "Run an automation now, ignoring its trigger and cooldown."},
    {"id": "agent_automations_idle", "method": "POST", "path": "/v1/agent/automations/idle", "category": "agent", "summary": "Report user idle state from the shell: {idle: bool, idleSeconds}. Drives idle and return automations."},
    {"id": "agent_automations_pause", "method": "POST", "path": "/v1/agent/automations/pause", "category": "agent", "summary": "Pause or resume all automations (optional paused flag)."},
    {"id": "agent_sessions_reset", "method": "POST", "path": "/v1/agent/sessions/reset", "category": "agent", "summary": "Forget the conversation and the recent runs."},
    {"id": "voice_status", "method": "GET", "path": "/v1/voice/status", "category": "voice", "summary": "Report installed Linux TTS engines (Piper, Kokoro, espeak-ng), voices, and readiness."},
    {"id": "voice_test", "method": "POST", "path": "/v1/voice/test", "category": "voice", "summary": "Speak a short test phrase using the active or requested TTS engine."},
    {"id": "voice_stop", "method": "POST", "path": "/v1/voice/stop", "category": "voice", "summary": "Immediately stop any active TTS voice playback."},
    {"id": "voice_listen", "method": "POST", "path": "/v1/voice/listen", "category": "voice", "summary": "Hold to talk, for the shell: {action: press|release|handsFree|finish|cancel}. The words arrive as a voice event on /v1/cursor/events."},
    {"id": "watch_status", "method": "GET", "path": "/v1/watch/status", "category": "watch", "summary": "Report whether Doji is actively watching a course/screen and how many slides and transcript segments were captured."},
    {"id": "watch_start", "method": "POST", "path": "/v1/watch/start", "category": "watch", "summary": "Start watching a window or screen, capturing changed slides and local Whisper desktop audio into a Markdown notes file."},
    {"id": "watch_stop", "method": "POST", "path": "/v1/watch/stop", "category": "watch", "summary": "Stop watching, flush the final audio chunk, and synthesize clean Markdown course notes."},
    {"id": "list_apps", "method": "POST", "path": "/v1/list_apps", "category": "discovery", "summary": "List running Hyprland applications."},
    {"id": "list_windows", "method": "POST", "path": "/v1/list_windows", "category": "discovery", "summary": "List Hyprland windows matching an app or title query."},
    {"id": "open_app", "method": "POST", "path": "/v1/open_app", "category": "action", "summary": "Focus an already-running app or launch a Linux .desktop application."},
    {"id": "observe_desktop", "method": "POST", "path": "/v1/observe_desktop", "category": "state", "summary": "Capture mouse position, open apps, frontmost windows, and active window screenshot + tree."},
    {"id": "get_window_state", "method": "POST", "path": "/v1/get_window_state", "category": "state", "summary": "Read screenshot and AT-SPI2 accessibility tree for one window."},
    {"id": "highlight_window", "method": "POST", "path": "/v1/highlight_window", "category": "action", "summary": "Focus a target window and glide the blue Doji cursor to its titlebar."},
    {"id": "point_at", "method": "POST", "path": "/v1/point_at", "category": "state", "summary": "Show the user where something is, with a few words next to it: {text, window?, elementIndex? or x, y, width, height, wait?}. Never clicks. Waits up to 45 s for the user to do it; the same again goes on waiting."},
    {"id": "your_turn", "method": "POST", "path": "/v1/your_turn", "category": "state", "summary": "In a game against the user: wait while they make their move: {clicks, window?, x, y, width, height of the board?}. Waits up to 45 s; the same again goes on waiting."},
    {"id": "fetch_window", "method": "POST", "path": "/v1/fetch_window", "category": "action", "summary": "Float a window and move it to the mouse pointer."},
    {"id": "click", "method": "POST", "path": "/v1/click", "category": "action", "summary": "Click an AT-SPI2 element or window-relative x/y coordinate."},
    {"id": "move_mouse", "method": "POST", "path": "/v1/move_mouse", "category": "action", "summary": "Smoothly move/hover the real mouse pointer to an element or coordinate."},
    {"id": "pointer_drag", "method": "POST", "path": "/v1/pointer_drag", "category": "action", "summary": "Real mouse press-hold-glide-release drag from a start point/element to an end point/element."},
    {"id": "mouse_down", "method": "POST", "path": "/v1/mouse_down", "category": "action", "summary": "Press and hold a mouse button at a target point or current position."},
    {"id": "mouse_up", "method": "POST", "path": "/v1/mouse_up", "category": "action", "summary": "Release a held mouse button (optionally after gliding to a point)."},
    {"id": "wait", "method": "POST", "path": "/v1/wait", "category": "action", "summary": "Pause briefly so UI transitions or page loads can settle."},
    {"id": "scroll", "method": "POST", "path": "/v1/scroll", "category": "action", "summary": "Scroll up, down, left, or right inside a target window."},
    {"id": "perform_secondary_action", "method": "POST", "path": "/v1/perform_secondary_action", "category": "action", "summary": "Invoke a named AT-SPI2 secondary action on an element."},
    {"id": "drag", "method": "POST", "path": "/v1/drag", "category": "action", "summary": "Move a Hyprland window to (toX, toY)."},
    {"id": "resize", "method": "POST", "path": "/v1/resize", "category": "action", "summary": "Resize a Hyprland window."},
    {"id": "set_window_frame", "method": "POST", "path": "/v1/set_window_frame", "category": "action", "summary": "Move and resize a Hyprland window in one call."},
    {"id": "type_text", "method": "POST", "path": "/v1/type_text", "category": "action", "summary": "Type text into a window."},
    {"id": "press_key", "method": "POST", "path": "/v1/press_key", "category": "action", "summary": "Press a key or chord (e.g. ctrl+l, return)."},
    {"id": "set_value", "method": "POST", "path": "/v1/set_value", "category": "action", "summary": "Set text or numeric value directly on an AT-SPI2 element."},
    {"id": "music_control", "method": "POST", "path": "/v1/music_control", "category": "action", "summary": "Control active MPRIS2 media playback (play, pause, next, previous)."},
    {"id": "open_url", "method": "POST", "path": "/v1/open_url", "category": "recipe", "summary": "Open a website or URL in the browser."},
    {"id": "search_web", "method": "POST", "path": "/v1/search_web", "category": "recipe", "summary": "Run a Google web search in the browser."},
    {"id": "search_site", "method": "POST", "path": "/v1/search_site", "category": "recipe", "summary": "Search YouTube, GitHub, Reddit, or any site."},
    {"id": "play_youtube", "method": "POST", "path": "/v1/play_youtube", "category": "recipe", "summary": "Find and play the top YouTube video for a query."},
    {"id": "clear_and_type", "method": "POST", "path": "/v1/clear_and_type", "category": "recipe", "summary": "Select all, clear, type, and optionally submit."},
    {"id": "find_in_app", "method": "POST", "path": "/v1/find_in_app", "category": "recipe", "summary": "Open Ctrl+F find and type a query."},
    {"id": "type_in_terminal", "method": "POST", "path": "/v1/type_in_terminal", "category": "recipe", "summary": "Focus or launch a terminal and type a command."},
    {"id": "close_window", "method": "POST", "path": "/v1/close_window", "category": "action", "summary": "Close a Hyprland window."},
    {"id": "toggle_fullscreen", "method": "POST", "path": "/v1/toggle_fullscreen", "category": "action", "summary": "Toggle maximized or fullscreen for a window."},
    {"id": "switch_workspace", "method": "POST", "path": "/v1/switch_workspace", "category": "action", "summary": "Switch to a Hyprland workspace."},
    {"id": "move_to_workspace", "method": "POST", "path": "/v1/move_to_workspace", "category": "action", "summary": "Move a window to another workspace (optionally following it)."},
    {"id": "get_clipboard", "method": "POST", "path": "/v1/get_clipboard", "category": "state", "summary": "Read text from the Wayland clipboard."},
    {"id": "set_clipboard", "method": "POST", "path": "/v1/set_clipboard", "category": "action", "summary": "Write text to the Wayland clipboard."},
    {"id": "volume_control", "method": "POST", "path": "/v1/volume_control", "category": "action", "summary": "Get, raise, lower, set, or mute system volume via PipeWire."},
    {"id": "omarchy_action", "method": "POST", "path": "/v1/omarchy_action", "category": "action", "summary": "Trigger an Omarchy menu or action (spotlight, menu, apps, clipboard, theme, system, lock, screenshot)."},
    {"id": "screenshot_screen", "method": "POST", "path": "/v1/screenshot_screen", "category": "state", "summary": "Capture a whole monitor screenshot."},
]


def bootstrap_routes(base_url: str) -> list[dict[str, Any]]:
    base = base_url.rstrip("/")
    return [
        {
            "id": r["id"],
            "method": r["method"],
            "path": r["path"],
            "url": f"{base}{r['path']}",
            "category": r["category"],
            "summary": r["summary"],
        }
        for r in ROUTE_SPECS
    ]


def public_routes_response() -> dict[str, Any]:
    return {
        "contractVersion": CONTRACT_VERSION,
        "guide": API_GUIDE,
        "routes": [
            {
                **r,
                "implementationStatus": "implemented",
                "notes": [],
            }
            for r in ROUTE_SPECS
        ],
    }
