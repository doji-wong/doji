"""Markdown prompt library: loads Doji's instruction files and assembles per-tier system prompts.

Shipped defaults live in ``doji_linux/prompts/``. Any file can be overridden by a file with
the same relative path under ``~/.config/doji/prompts/``. Files are re-read when their mtime
changes, so edits apply to the next request without restarting the daemon.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from ..branding import BUNDLED_PROMPTS_DIR, IS_MAC, user_memory_path, user_prompts_dir

TIERS = ("answer", "quick", "task")

MEMORY_CHAR_LIMIT = 2000

USER_MEMORY_HEADER = (
    "# About me\n\n"
    "Facts Doji should remember about you. Edit freely. Doji appends a line here when you\n"
    "ask it to remember something. One fact per line, starting with `- `.\n\n"
)

# Used only if AGENT.md is missing from both the user and bundled directories.
FALLBACK_AGENT = """\
You are Doji, a local Arch Linux (Omarchy / Hyprland) desktop and coworking agent on the user's machine.
Act directly and concisely. Use Doji's desktop tools for anything on screen. Never run destructive or
irreversible commands unless the user names the exact target. Finish with a 1-3 sentence plain summary;
it is shown on a small card.
"""

# The prompts are written for Omarchy. On a Mac these parts of Doji's own files say something else.
ON_A_MAC = {
    "user's own Arch Linux\nmachine (Omarchy, Hyprland, Wayland).": (
        "user's own Mac\n(macOS, zsh)."
    ),
    "It runs Omarchy: Arch Linux with Hyprland.": "It is a Mac.",
    "repositioning a Hyprland window.)": "repositioning a window.)",
    "`music_control`, `omarchy_action`.": "`music_control`.",
    "`switch_workspace`, `move_to_workspace`,\n   `toggle_fullscreen`, `close_window`, `set_window_frame`, `volume_control`,": "`toggle_fullscreen`, `close_window`, `set_window_frame`, `volume_control`,",
    "`volume_control`, `music_control`, `switch_workspace`,\n   `move_to_workspace`, `toggle_fullscreen`,": "`volume_control`, `music_control`, `toggle_fullscreen`,",
    "## Verifying\n": (
        "On this Mac `ctrl+c`, `ctrl+v`, `ctrl+l` and so on press Command, which you can also write as `cmd`; in a terminal `ctrl` is Control.\n"
        "`BackSpace` deletes to the left. Windows on another Space aren't listed: `open_app` goes there. Don't use `osascript` or\n"
        "`screencapture`: they go around what the user allowed. If a tool says Doji may not use the screen yet, stop and tell the user.\n\n"
        "## Verifying\n"
    ),
    "`omarchy_action` (`spotlight`, `menu`, `apps`, `clipboard`, `theme`, `system`,\n   `lock`, `screenshot`), ": "",
    "local Arch Linux (Omarchy / Hyprland) desktop": "local desktop",
}

_MODE_MARKER = re.compile(r"^<!--\s*mode:([a-z_]+)\s*-->\s*$", re.MULTILINE)
_INTERACTION_MARKER = re.compile(r"^<!--\s*interaction:([a-z_]+)\s*-->\s*$", re.MULTILINE)


class PromptLibrary:
    def __init__(
        self,
        bundled_dir: Path | None = None,
        user_dir: Path | None = None,
        memory_path: Path | None = None,
    ) -> None:
        self._bundled_dir = bundled_dir or BUNDLED_PROMPTS_DIR
        self._user_dir = user_dir or user_prompts_dir()
        self._memory_path = memory_path or user_memory_path()
        self._lock = threading.Lock()
        self._cache: dict[Path, tuple[float, str]] = {}

    @property
    def memory_path(self) -> Path:
        return self._memory_path

    # ---- loading -------------------------------------------------------

    def _read_cached(self, path: Path) -> str | None:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        with self._lock:
            hit = self._cache.get(path)
            if hit and hit[0] == mtime:
                return hit[1]
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        with self._lock:
            self._cache[path] = (mtime, text)
        return text

    def source_of(self, name: str) -> Path | None:
        for base in (self._user_dir, self._bundled_dir):
            candidate = base / name
            if candidate.is_file():
                return candidate
        return None

    def load(self, name: str) -> str:
        """Return the text of a prompt file (user override first), or '' / a fallback if missing."""
        src = self.source_of(name)
        text = self._read_cached(src) if src else None
        if text is None:
            text = FALLBACK_AGENT if name == "AGENT.md" else ""
        if IS_MAC:
            for words, instead in ON_A_MAC.items():
                text = text.replace(words, instead)
        return text.strip() + "\n" if text else ""

    @staticmethod
    def _select_marked_section(raw: str, marker_re: re.Pattern[str], selected: str, fallback: str) -> str:
        markers = list(marker_re.finditer(raw))
        if not markers:
            return raw
        common = raw[: markers[0].start()].rstrip()
        chosen = ""
        for i, m in enumerate(markers):
            if m.group(1) == selected:
                end = markers[i + 1].start() if i + 1 < len(markers) else len(raw)
                chosen = raw[m.end() : end].strip()
                break
        if not chosen and selected != fallback:
            return PromptLibrary._select_marked_section(raw, marker_re, fallback, fallback)
        if not chosen:
            return common + "\n"
        return f"{common}\n\n{chosen}\n" if common else f"{chosen}\n"

    def safety_for(self, mode: str) -> str:
        """SAFETY.md with only the section for the active safetyMode kept."""
        raw = self.load("SAFETY.md")
        return self._select_marked_section(raw, _MODE_MARKER, mode, "auto_with_guardrails")

    def load_for_interaction(self, name: str, interaction_mode: str = "end_user") -> str:
        """Load a prompt file keeping only the active interactionMode section (if marked)."""
        raw = self.load(name)
        return self._select_marked_section(raw, _INTERACTION_MARKER, interaction_mode, "end_user")

    # ---- memory --------------------------------------------------------

    def ensure_memory_file(self) -> Path:
        path = self._memory_path
        if not path.exists():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(USER_MEMORY_HEADER, encoding="utf-8")
            except OSError:
                pass
        return path

    def read_memory(self, limit: int = MEMORY_CHAR_LIMIT) -> str:
        """The user's saved facts (without the default header), newest kept if over the limit.

        Read-only: the file is created by the daemon at startup (ensure_memory_file), and the agent
        creates it itself if it is missing when it saves a fact.
        """
        text = self._read_cached(self._memory_path) or ""
        if text.startswith(USER_MEMORY_HEADER):
            text = text[len(USER_MEMORY_HEADER) :]
        text = text.strip()
        if len(text) > limit:
            tail = text[-limit:]
            # Start at a line boundary so the first fact is not cut in half.
            nl = tail.find("\n")
            tail = tail[nl + 1 :] if 0 <= nl < 200 else tail
            text = "(older entries omitted)\n" + tail
        return text

    # ---- assembly ------------------------------------------------------

    def compose_system_prompt(
        self,
        tier: str,
        *,
        safety_mode: str,
        workspace_dir: str,
        base_url: str,
        include_memory: bool = True,
        has_mcp: bool = True,
        interaction_mode: str = "end_user",
    ) -> str:
        tier = tier if tier in TIERS else "task"
        parts = [
            self.load_for_interaction("AGENT.md", interaction_mode),
            self.safety_for(safety_mode),
        ]
        if tier != "answer":
            parts.append(self.load_for_interaction("TOOLS.md", interaction_mode))
            if not has_mcp:
                parts.append(
                    "## Direct HTTP desktop calls (no MCP loaded)\n\n"
                    "Doji's MCP tools are not attached in this session. Do NOT search for MCP tools or probe `/v1/tools`.\n"
                    "Call Doji's local HTTP API directly with `curl -sS -K \"${TMPDIR:-/tmp}/doji/curl-auth\" -X POST {{baseURL}}/v1/<action> -H 'Content-Type: application/json' -d '{...}'`.\n"
                    "Common endpoints: `open_app` (`{\"app\":\"...\"}`), `open_url` (`{\"url\":\"...\",\"newTab\":true}`), "
                    "`click` (`{\"window\":\"...\",\"x\":100,\"y\":200}`), `move_mouse` (`{\"window\":\"...\",\"x\":100,\"y\":200}`), "
                    "`pointer_drag` (`{\"window\":\"...\",\"fromX\":100,\"fromY\":200,\"toX\":300,\"toY\":200}`), "
                    "`type_text` (`{\"window\":\"...\",\"text\":\"...\"}`), `press_key` (`{\"window\":\"...\",\"key\":\"ctrl+t\"}`), "
                    "`scroll` (`{\"window\":\"...\",\"direction\":\"down\",\"pages\":2}`), `wait` (`{\"seconds\":1}`), "
                    "`get_window_state` (`{\"window\":\"...\"}`), `list_windows` (`{}`).\n"
                    "To stay fast, use larger scroll steps (`\"pages\":3` when scanning a long page) and chain an action "
                    "with `get_window_state` in one shell command (`curl ... && sleep 0.3 && curl ...`) instead of separate turns.\n"
                )
        parts.append(self.load_for_interaction(f"tiers/{tier}.md", interaction_mode))
        if include_memory:
            memory_rules = self.load("MEMORY.md")
            facts = self.read_memory() or "(nothing saved yet)"
            parts.append(f"{memory_rules}\n## About the user\n\n{facts}\n")

        text = "\n".join(p.strip() + "\n" for p in parts if p and p.strip())
        return (
            text.replace("{{workspaceDir}}", workspace_dir or str(Path.home()))
            .replace("{{baseURL}}", base_url or "http://127.0.0.1:<doji-port>")
            .replace("{{userMemoryPath}}", str(self._memory_path))
        )
