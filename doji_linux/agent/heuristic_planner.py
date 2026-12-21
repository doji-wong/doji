"""Instant deterministic fast-path parser & executor for common 1-step Linux desktop commands."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..branding import CONTRACT_VERSION
from ..desktop_service import KNOWN_SITES, DesktopService
from ..linux.hyprland import APP_ALIASES
from .classifier import is_desktop_observation_prompt, normalize_agent_text
from .filipino import in_english


@dataclass
class HeuristicCommand:
    intent: str
    target: str | None = None
    text: str | None = None
    key: str | None = None
    direction: str | None = None
    numbers: list[float] | None = None
    site: str | None = None
    action: str | None = None
    new_tab: bool = False
    browser: str | None = None


_BROWSER_NAMES = (
    r"microsoft\s+edge|google\s+chrome|brave\s+browser|zen\s+browser|"
    r"edge|chrome|chromium|safari|firefox|brave|arc|zen|vivaldi|opera|orion|librewolf|helium"
)
_TRAILING_BROWSER_RE = re.compile(rf"(?i)\s+(?:using|in|with|on)\s+(?:the\s+)?(?P<browser>{_BROWSER_NAMES})$")
_WEB_SITES_RE = "|".join(re.escape(k) for k in sorted(KNOWN_SITES, key=len, reverse=True))


def _strip_browser_phrase(text: str) -> tuple[str, str | None]:
    """Strip a trailing browser qualifier like 'using edge' or 'in safari' and return (cleaned, browser)."""
    m = _TRAILING_BROWSER_RE.search(text)
    if not m:
        return text, None
    cleaned = text[: m.start()].strip()
    cleaned = re.sub(r"(?i)[\s,]+(for me|please|pls)$", "", cleaned).strip()
    return cleaned, m.group("browser").strip()


def _strip_tab_phrase(text: str) -> tuple[str, bool | None]:
    """Strip 'in/on (a) new tab' or 'in this/current tab' modifiers and return (cleaned, new_tab_override)."""
    updated = re.sub(r"(?i)\s+(?:in|on)\s+(?:a\s+)?new\s+tab$", "", text).strip()
    if updated != text:
        return updated, True
    updated = re.sub(r"(?i)^(?:in|on)\s+(?:a\s+)?new\s+tab\s+", "", text).strip()
    if updated != text:
        return updated, True
    updated = re.sub(r"(?i)\s+(?:in|on)\s+(?:this|the\s+current|current|same)\s+tab$", "", text).strip()
    if updated != text:
        return updated, False
    return text, None


def _strip_new_tab_phrase(text: str) -> tuple[str, bool]:
    cleaned, override = _strip_tab_phrase(text)
    return cleaned, bool(override is True)


_VAGUE_MEDIA_QUERIES = frozenset(
    {
        "music",
        "some music",
        "my music",
        "my favorite music",
        "my favourite music",
        "favorite music",
        "favourite music",
        "a song",
        "something",
        "something nice",
        "a video",
        "the video",
        "this video",
        "that video",
        "first video",
        "the first video",
        "second video",
        "the second video",
        "next video",
        "the next video",
        "anything",
    }
)


def _canonical_prompt(prompt: str) -> str:
    """The command without the words around it. Speech comes as a sentence: "Hey Doji, open Firefox, please."""
    value = in_english(prompt)
    value = re.sub(r"(?i)^(?:(?:hey|hi|hello|ok|okay)[\s,]+)?doji\b[\s,:.!]*", "", value)
    value = re.sub(r"(?i)^(?:hey|hi|hello|ok|okay)[\s,:.!]+(?=\S)", "", value)
    value = re.sub(r"(?i)^(can you|could you|would you|please|pls|help me)\s+", "", value)
    value = re.sub(r"(?i)[\s,]+(for me|please|pls)[.?!]*$", "", value)
    return value.strip().rstrip("?!. ")


def _thing(name: str) -> str:
    """"the calculator app" -> "calculator", the way people say it."""
    bare = re.sub(r"(?i)^(?:the|my)\s+(?!\w*\s*window$)", "", name.strip())
    return re.sub(r"(?i)\s+(?:app|application|program)$", "", bare).strip() or name.strip()


# What "a bit" and "a lot" mean for a scroll, in pages. A page is four notches of the wheel.
_PAGES_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_SCROLL_AMOUNT = (
    r"(?:\s+(?:by\s+)?(?P<how>a\s+(?:little\s+)?bit|a\s+little|slightly|a\s+lot|a\s+ton|(?:a\s+)?page|"
    r"(?P<count>\d{1,2}|one|two|three|four|five)(?:\s+(?:times|pages?))?))?"
)
# Words that open a task, not text to type: "type up a report" is for the agent, "type hello" is not.
_NOT_TYPED = frozenset(
    "up out a an the my me some something anything that this it your our in into on as for to with about of and".split()
)
# macOS calls it Movies.
_USER_FOLDERS = {"videos": ("Videos", "Movies"), "movies": ("Movies", "Videos"), "home": ("",)}
# After "again" or "a little more" this long, the last scroll, volume change or skip is still the one meant.
REPEAT_SECONDS = 15.0
NOTHING_TO_REPEAT = "There is nothing to repeat."
OPEN_IT_FIRST = "Open the app first, then ask for private mode."
BLIND_TYPING = "I can't tell that a text box has the keyboard, so I didn't type. Click where it should go and try again."


def _scroll_pages(how: str | None, count: str | None) -> float:
    if count:
        return float(min(10, _PAGES_WORDS.get(count.lower()) or int(count)))
    text = (how or "").lower()
    if not text or "page" in text:
        return 1.0
    return 3.0 if ("lot" in text or "ton" in text) else 0.5


def _typed_text(raw: str) -> str | None:
    """The words after "type", when they are text to type and not a task."""
    raw = raw.strip()
    quoted = re.fullmatch(r"""["“'‘](.{1,500})["”'’]""", raw, re.S)
    if quoted:
        return quoted.group(1)
    words = raw.split()
    if not 1 <= len(words) <= 4 or words[0].lower() in _NOT_TYPED or len(raw) > 80:
        return None
    if re.search(r"(?i)\b(and|then|press|enter|return|submit|send)\b", raw):
        return None
    return raw


_PRIVATE_OFF = re.compile(
    r"(?:(?:turn|switch) off|stop|end|leave|exit|disable) (?:the )?private mode|(?:turn|switch) (?:the )?private mode off|private mode off"
    r"|(?:show|share|see|look at) everything again"
)
_PRIVATE_ON = re.compile(
    r"(?:(?:turn|switch) on |start |enable |use )?(?:the )?private mode(?: on)?(?: (?:for|with|in) (?P<app>.+))?"
    r"|(?:turn|switch) (?:the )?private mode on"
    r"|only (?:look at|see|use|share|show) this(?: app| window)?|(?:look at|see|use|share|show) only this(?: app| window)?"
    r"|(?:only share|share only) (?P<shared>.+)"
)


def _private_mode(norm: str) -> HeuristicCommand | None:
    """"private mode", "share only Firefox", "turn off private mode"."""
    if _PRIVATE_OFF.fullmatch(norm):
        return HeuristicCommand(intent="private_mode", action="off")
    m = _PRIVATE_ON.fullmatch(norm)
    return HeuristicCommand(intent="private_mode", target=m["app"] or m["shared"] or "this", action="on") if m else None


def parse_single_command(prompt: str) -> HeuristicCommand | None:
    """Parse reliable single-step commands. Multi-step or ambiguous prompts return None (delegated to coding agent)."""
    original = _canonical_prompt(prompt)
    norm = normalize_agent_text(original)
    if not norm or is_desktop_observation_prompt(prompt):
        return None
    # Multi-step prompts always go to the coding agent for full reasoning
    if re.search(r"\b(then|and then)\b", norm):
        return None

    # Open an existing local file or folder by path ("open ~/Downloads/a.pdf", 'open "/x/my file.pdf"')
    m = re.match(r'(?i)^(?:open|show)\s+(?:"([^"]+)"|\'([^\']+)\'|((?:~|/)\S*))$', original)
    if m:
        path = os.path.expanduser(m.group(1) or m.group(2) or m.group(3))
        if os.path.isabs(path) and os.path.exists(path):
            return HeuristicCommand(intent="open_file", target=path)

    if private := _private_mode(norm):
        return private

    # Music controls
    music_map = {
        "play music": "play",
        "start music": "play",
        "resume music": "play",
        "pause music": "pause",
        "pause playback": "pause",
        "stop music": "stop",
        "stop playback": "stop",
        "play pause": "playPause",
        "toggle music": "playPause",
        "toggle playback": "playPause",
        "next song": "next",
        "next track": "next",
        "skip song": "next",
        "skip track": "next",
        "previous song": "previous",
        "previous track": "previous",
        "last song": "previous",
        "last track": "previous",
        "play next song": "next",
        "play next track": "next",
        "play previous song": "previous",
        "play previous track": "previous",
        "pause song": "pause",
        "play song": "play",
    }
    # "pause the music", "skip this song": the little words in between don't change what is meant.
    music_norm = re.sub(r"\b(?:the|my|this|that|current)\s+", "", norm)
    if music_norm in music_map:
        return HeuristicCommand(intent="music_control", action=music_map[music_norm])
    if norm in ("again", "once more", "one more time", "do it again", "again please"):
        return HeuristicCommand(intent="repeat")
    if norm in ("a little more", "a bit more", "little more", "a bit again", "a little again"):
        return HeuristicCommand(intent="repeat", action="half")

    # Volume
    volume_map = {
        "mute": "mute",
        "mute audio": "mute",
        "mute sound": "mute",
        "mute volume": "mute",
        "unmute": "unmute",
        "unmute audio": "unmute",
        "unmute sound": "unmute",
        "louder": "up",
        "quieter": "down",
        "volume up": "up",
        "volume down": "down",
        "turn it up": "up",
        "turn it down": "down",
        "turn up the volume": "up",
        "turn down the volume": "down",
        "turn the volume up": "up",
        "turn the volume down": "down",
        "raise volume": "up",
        "raise the volume": "up",
        "lower volume": "down",
        "lower the volume": "down",
        "what is the volume": "get",
        "whats the volume": "get",
    }
    if norm in volume_map:
        return HeuristicCommand(intent="volume", action=volume_map[norm], numbers=[5.0])
    m = re.match(
        r"(?i)^(?:(?:set|turn|put|bring|change|lower|raise|increase|decrease|reduce)\s+)?(?:(?:up|down)\s+)?(?:the\s+)?volume\s+(?:(?:up\s+|down\s+)?(?:to|at)\s+)?(\d{1,3})\s*(?:%|percent)?$",
        original,
    )
    if m:
        return HeuristicCommand(intent="volume", action="set", numbers=[float(min(100, int(m.group(1))))])
    m = re.match(r"(?i)^(?:turn\s+)?(?:the\s+)?volume\s+(up|down)\s+(?:by\s+)?(\d{1,3})\s*(?:%|percent)?$", original)
    if m:
        return HeuristicCommand(intent="volume", action=m.group(1).lower(), numbers=[float(m.group(2))])
    m = re.match(
        r"(?i)^(?:(increase|raise|boost|turn\s+up)|(decrease|lower|reduce|turn\s+down))\s+(?:the\s+)?volume(?:\s+(a\s+bit(?:\s+enough)?|a\s+little|slightly|a\s+lot|more|less|enough))?$",
        original,
    )
    if m:
        action = "up" if m.group(1) else "down"
        mod = (m.group(3) or "").lower()
        amt = 15.0 if "lot" in mod else (5.0 if any(w in mod for w in ("bit", "little", "slightly")) else 10.0)
        return HeuristicCommand(intent="volume", action=action, numbers=[amt])
    m = re.match(r"(?i)^make\s+it\s+(louder|quieter|softer)(?:\s+(a\s+bit|a\s+little|a\s+lot))?$", original)
    if m:
        action = "up" if m.group(1).lower() == "louder" else "down"
        amt = 15.0 if m.group(2) and "lot" in m.group(2).lower() else 5.0
        return HeuristicCommand(intent="volume", action=action, numbers=[amt])

    # A folder in the home folder, said by name
    m = re.match(r"(?i)^(?:open|show)\s+(?:the\s+|my\s+)?(downloads|documents|pictures|music|videos|movies|desktop|home)\s+folder$", original)
    if m:
        name = m.group(1).lower()
        for folder in _USER_FOLDERS.get(name, (name.capitalize(),)):
            if (path := Path.home() / folder).is_dir():
                return HeuristicCommand(intent="open_file", target=str(path))

    # A screenshot: the system asks what to capture
    if re.match(r"(?i)^(?:(?:take|grab|capture|make)\s+(?:a\s+|the\s+)?)?(?:screen\s?shot|screen\s+capture|screen)$", original) and re.search(
        r"(?i)screen\s?shot|screen\s+capture|^(?:take|grab|capture)\b", original
    ):
        return HeuristicCommand(intent="omarchy_action", action="screenshot")

    # Workspaces
    m = re.match(r"(?i)^(?:switch|change|go|move)\s+workspace\s+(?:to\s+)?(\S+)$", original)
    if m:
        return HeuristicCommand(intent="switch_workspace", target=m.group(1))
    m = re.match(r"(?i)^(?:go\s+to|switch\s+to|move\s+to|open|show)?\s*workspace\s+(\S+)$", original)
    if m:
        return HeuristicCommand(intent="switch_workspace", target=m.group(1))
    m = re.match(r"(?i)^(?:move|send|throw)\s+(.+?)\s+to\s+workspace\s+(\S+?)(\s+and\s+follow)?$", original)
    if m:
        return HeuristicCommand(
            intent="move_to_workspace",
            target=m.group(1).strip(),
            text=m.group(2),
            action="follow" if m.group(3) else None,
        )

    # Omarchy desktop menus & system actions
    omarchy_map = {
        "spotlight": "spotlight",
        "spotlight search": "spotlight",
        "open spotlight": "spotlight",
        "open spotlight search": "spotlight",
        "show spotlight": "spotlight",
        "omarchy menu": "menu",
        "open omarchy menu": "menu",
        "show omarchy menu": "menu",
        "open menu": "menu",
        "open apps": "apps",
        "open apps menu": "apps",
        "open app launcher": "apps",
        "open launcher": "apps",
        "app launcher": "apps",
        "launcher": "apps",
        "open clipboard": "clipboard",
        "clipboard history": "clipboard",
        "open clipboard history": "clipboard",
        "show clipboard": "clipboard",
        "clipboard manager": "clipboard",
        "open theme menu": "theme",
        "theme menu": "theme",
        "open system menu": "system",
        "system menu": "system",
        "lock screen": "lock",
        "lock computer": "lock",
        "lock system": "lock",
        "lock my screen": "lock",
    }
    if omarchy_map.get(norm) in DesktopService.system_actions():
        return HeuristicCommand(intent="omarchy_action", action=omarchy_map[norm])

    # Instant browser tab controls
    browser_tab_map = {
        "new tab": "ctrl+t",
        "open new tab": "ctrl+t",
        "open a new tab": "ctrl+t",
        "close tab": "ctrl+w",
        "close this tab": "ctrl+w",
        "close current tab": "ctrl+w",
        "reopen tab": "ctrl+shift+t",
        "reopen closed tab": "ctrl+shift+t",
        "reopen last tab": "ctrl+shift+t",
        "next tab": "ctrl+Tab",
        "previous tab": "ctrl+shift+Tab",
        "prev tab": "ctrl+shift+Tab",
        "refresh": "ctrl+r",
        "refresh page": "ctrl+r",
        "refresh tab": "ctrl+r",
        "reload": "ctrl+r",
        "reload page": "ctrl+r",
        "reload tab": "ctrl+r",
    }
    if norm in browser_tab_map:
        return HeuristicCommand(intent="browser_key", key=browser_tab_map[norm])

    # Close / maximize window
    m = re.match(r"(?i)^(?:close|quit|exit)\s+(.{1,60})$", original)
    if m and not re.search(r"\b(and|then|tab|tabs|file|files|folder|issue|pr|pull)\b", m.group(1).lower()):
        return HeuristicCommand(intent="close_window", target=_thing(m.group(1)))
    m = re.match(r"(?i)^(maximize|maximise|fullscreen|full\s+screen|unmaximize|unmaximise)\s*(.{0,60})$", original)
    if m:
        mode = "fullscreen" if "full" in m.group(1).lower() else "maximized"
        return HeuristicCommand(intent="fullscreen", target=m.group(2).strip() or None, action=mode)

    # Browser navigation & search. Pages open in a new tab, so nothing the user has open is
    # replaced, unless they say "in this tab".
    web_prompt, tab_override = _strip_tab_phrase(original)
    web_prompt, target_browser = _strip_browser_phrase(web_prompt)
    # Handle "open youtube using edge in a new tab" / "open youtube in a new tab using edge" in either order.
    if tab_override is None:
        web_prompt, tab_override = _strip_tab_phrase(web_prompt)
    wants_new_tab = tab_override is not False

    # Direct YouTube playback
    m = re.match(r"(?i)^play\s+(.+?)\s+on\s+youtube$", web_prompt)
    if not m:
        m = re.match(r"(?i)^(?:youtube\s+play|play\s+youtube)\s+(.+)$", web_prompt)
    if m:
        q = m.group(1).strip()
        if q and normalize_agent_text(q) not in _VAGUE_MEDIA_QUERIES:
            return HeuristicCommand(intent="play_youtube", text=q, new_tab=wants_new_tab, browser=target_browser)
    m = re.match(
        rf"(?i)^(?:open|go\s+to)\s+youtube(?:\s+(?:using|in|with|on)\s+(?:the\s+)?(?P<browser>{_BROWSER_NAMES}))?\s+(?:and|then)\s+play\s+(?P<query>.+)$",
        web_prompt,
    )
    if m:
        q = m.group("query").strip()
        if q and normalize_agent_text(q) not in _VAGUE_MEDIA_QUERIES:
            return HeuristicCommand(
                intent="play_youtube",
                text=q,
                new_tab=wants_new_tab,
                browser=target_browser or (m.group("browser").strip() if m.group("browser") else None),
            )

    # Search YouTube / GitHub / Reddit
    m = re.match(r"(?i)^search\s+(youtube|github|reddit)\s+for\s+(.+)$", web_prompt)
    if m:
        return HeuristicCommand(intent="search_site", site=m.group(1), text=m.group(2).strip(), new_tab=wants_new_tab, browser=target_browser)
    m = re.match(r"(?i)^search\s+(.+?)\s+(?:on|in)\s+(youtube|github|reddit)$", web_prompt)
    if m:
        return HeuristicCommand(intent="search_site", site=m.group(2), text=m.group(1).strip(), new_tab=wants_new_tab, browser=target_browser)
    m = re.match(r"(?i)^search\s+(youtube|github|reddit)$", web_prompt)
    if m:
        return HeuristicCommand(intent="open_url", target=m.group(1).strip(), new_tab=wants_new_tab, browser=target_browser)

    # Web search
    m = re.match(r"(?i)^(?:search(?:\s+the\s+web|\s+web|\s+online|\s+google)?\s+for|google|look\s+up)\s+(.+)$", web_prompt)
    if m:
        return HeuristicCommand(intent="search_web", text=m.group(1).strip(), new_tab=wants_new_tab, browser=target_browser)

    # Open obvious website / URL (including "open medium using edge" or "open my gmail")
    m = re.match(
        rf"(?i)^(?:open|visit|go\s+to)\s+(?:(?:my|our)\s+)?(https?://\S+|\S+\.(?:com|org|io|dev|ai|net|so|app|gg)\S*|{_WEB_SITES_RE})$",
        web_prompt,
    )
    if m:
        return HeuristicCommand(intent="open_url", target=m.group(1).strip(), new_tab=wants_new_tab, browser=target_browser)

    # Window geometry: set frame / move / resize
    m = re.match(r"(?i)^set\s+frame\s+(.+?)\s+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)[,\s]+(\d+(?:\.\d+)?)[,\s]+(\d+(?:\.\d+)?)$", original)
    if m:
        return HeuristicCommand(
            intent="set_window_frame",
            target=m.group(1).strip(),
            numbers=[float(m.group(i)) for i in range(2, 6)],
        )

    m = re.match(r"(?i)^move\s+(.+?)\s+to\s+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)$", original)
    if m:
        return HeuristicCommand(
            intent="move_window",
            target=m.group(1).strip(),
            numbers=[float(m.group(2)), float(m.group(3))],
        )

    m = re.match(r"(?i)^resize\s+(.+?)\s+to\s+(\d+(?:\.\d+)?)[,\sx]+(\d+(?:\.\d+)?)$", original)
    if m:
        return HeuristicCommand(
            intent="resize_window",
            target=m.group(1).strip(),
            numbers=[float(m.group(2)), float(m.group(3))],
        )

    # Fetch window to cursor
    m = re.match(r"(?i)^(?:fetch|bring\s+over|pull)\s+(.+?)(?:\s+here|\s+to\s+my\s+cursor)?$", original)
    if m:
        return HeuristicCommand(intent="fetch_window", target=m.group(1).strip())

    # Highlight window
    m = re.match(r"(?i)^(?:highlight|focus(?:\s+on)?)\s+(.+)$", original)
    if m:
        return HeuristicCommand(intent="highlight_window", target=m.group(1).strip())

    # Open / switch to single app (guard against complex Cowork prompts like "open X and organize Y" or "open X using Y")
    m = re.match(r"(?i)^(?:open|launch|start|switch\s+to|activate)\s+([a-zA-Z0-9\s\.\-_]{1,36})$", original)
    if m:
        target = _thing(m.group(1))
        if not any(word in target.lower().split() for word in ("and", "with", "using", "in", "for", "from", "folder", "file", "files", "project", "repo")):
            return HeuristicCommand(intent="open_app", target=target)

    # Common instant single-key editing shortcuts (in the focused window)
    quick_key_map = {
        "copy": "ctrl+c",
        "copy that": "ctrl+c",
        "copy this": "ctrl+c",
        "paste": "ctrl+v",
        "paste it": "ctrl+v",
        "paste here": "ctrl+v",
        "cut": "ctrl+x",
        "select all": "ctrl+a",
        "save": "ctrl+s",
        "save file": "ctrl+s",
        "save this": "ctrl+s",
    }
    if norm in quick_key_map:
        return HeuristicCommand(intent="press_key", key=quick_key_map[norm])

    # Zoom, in the window that has the focus
    m = re.match(r"(?i)^zoom\s+(in|out)$", original)
    if m:
        return HeuristicCommand(intent="press_key", key="ctrl+equal" if m.group(1).lower() == "in" else "ctrl+minus")
    if re.match(r"(?i)^(?:reset\s+zoom|zoom\s+reset|actual\s+size|normal\s+zoom)$", original):
        return HeuristicCommand(intent="press_key", key="ctrl+0")

    # Press key in window
    m = re.match(r"(?i)^press\s+([a-zA-Z0-9\+\s_-]+?)(?:\s+in\s+(.+))?$", original)
    if m:
        return HeuristicCommand(intent="press_key", key=m.group(1).strip(), target=m.group(2).strip() if m.group(2) else None)

    # Scroll direction, and how far
    m = re.match(r"(?i)^scroll\s+(up|down|left|right)" + _SCROLL_AMOUNT + r"(?:\s+in\s+(?P<where>.+))?$", original)
    if m:
        where = m.group("where")
        return HeuristicCommand(
            intent="scroll", direction=m.group(1).lower(), numbers=[_scroll_pages(m.group("how"), m.group("count"))], target=where.strip() if where else None
        )
    m = re.match(r"(?i)^page\s+(up|down)$", original)
    if m:
        return HeuristicCommand(intent="scroll", direction=m.group(1).lower(), numbers=[1.0])
    m = re.match(r"(?i)^(?:scroll|jump|go)\s+to\s+(?:the\s+)?(top|bottom)(?:\s+of\s+(?:the\s+)?(?:page|window))?(?:\s+in\s+(.+))?$", original)
    if m:
        return HeuristicCommand(intent="press_key", key="Home" if m.group(1).lower() == "top" else "End", target=m.group(2).strip() if m.group(2) else None)

    # Type text into window
    m = re.match(r"(?i)^type\s+(.+?)\s+(?:into|in)\s+(.+)$", original)
    if m:
        return HeuristicCommand(intent="type_text", text=m.group(1).strip().strip('"').strip("'"), target=m.group(2).strip())
    # "type hello": into whatever has the focus. The guard looks at it like any typing.
    m = re.match(r"(?i)^type\s+(.+)$", original)
    if m and (typed := _typed_text(m.group(1))) is not None:
        return HeuristicCommand(intent="type_text", text=typed)

    return None


_COMPOUND_SPLIT_RE = re.compile(r"(?i)\s*(?:;\s*|,\s*(?:and\s+)?(?:then\s+)?|\band\s+then\b|\bthen\b|\band\b)\s*")


def parse_compound_commands(prompt: str) -> list[HeuristicCommand] | None:
    """Parse 2..4 chained deterministic commands (e.g. 'open firefox and maximize it').

    Returns None if any clause is not a reliable deterministic command, so multi-step
    Cowork/LLM tasks still delegate cleanly to the coding agent.
    """
    original = _canonical_prompt(prompt)
    if not original or is_desktop_observation_prompt(prompt):
        return None
    if parse_single_command(original) is not None:
        return None
    parts = [p.strip() for p in _COMPOUND_SPLIT_RE.split(original) if p and p.strip()]
    if len(parts) < 2 or len(parts) > 4:
        return None
    cmds: list[HeuristicCommand] = []
    for part in parts:
        cmd = parse_single_command(part)
        if cmd is None:
            return None
        cmds.append(cmd)
    return cmds


def command_to_replayable_action(cmd: HeuristicCommand) -> dict[str, Any] | None:
    """Convert a parsed HeuristicCommand into a SkillMemory replayable {'tool', 'args'} dict."""
    if cmd.intent == "music_control":
        return {"tool": "music_control", "args": {"action": cmd.action or "playPause"}}
    if cmd.intent == "volume":
        return {"tool": "volume_control", "args": {"action": cmd.action or "get", "amount": int((cmd.numbers or [5.0])[0])}}
    if cmd.intent == "switch_workspace":
        return {"tool": "switch_workspace", "args": {"workspace": cmd.target or ""}}
    if cmd.intent == "move_to_workspace":
        return {"tool": "move_to_workspace", "args": {"window": cmd.target or "", "workspace": cmd.text or "", "follow": cmd.action == "follow"}}
    if cmd.intent == "close_window":
        return {"tool": "close_window", "args": {"window": cmd.target or ""}}
    if cmd.intent == "fullscreen":
        return {"tool": "toggle_fullscreen", "args": {"window": cmd.target or "", "mode": cmd.action or "maximized"}}
    if cmd.intent == "omarchy_action":
        return {"tool": "omarchy_action", "args": {"action": cmd.action or "spotlight"}}
    if cmd.intent == "open_file":
        return {"tool": "open_file", "args": {"path": cmd.target or ""}}
    if cmd.intent == "open_url":
        return {"tool": "open_url", "args": {"url": cmd.target or "", "newTab": bool(cmd.new_tab), **({"browser": cmd.browser} if cmd.browser else {})}}
    if cmd.intent == "search_web":
        return {"tool": "search_web", "args": {"query": cmd.text or "", "newTab": bool(cmd.new_tab), **({"browser": cmd.browser} if cmd.browser else {})}}
    if cmd.intent == "search_site":
        return {"tool": "search_site", "args": {"site": cmd.site or "YouTube", "query": cmd.text or "", "newTab": bool(cmd.new_tab), **({"browser": cmd.browser} if cmd.browser else {})}}
    if cmd.intent == "play_youtube":
        return {"tool": "play_youtube", "args": {"query": cmd.text or "", "newTab": bool(cmd.new_tab), **({"browser": cmd.browser} if cmd.browser else {})}}
    if cmd.intent == "open_app":
        return {"tool": "open_app", "args": {"app": cmd.target or ""}}
    if cmd.intent == "highlight_window":
        return {"tool": "highlight_window", "args": {"window": cmd.target or ""}}
    if cmd.intent == "fetch_window":
        return {"tool": "fetch_window", "args": {"window": cmd.target or ""}}
    if cmd.intent == "scroll":
        return {"tool": "scroll", "args": {"window": cmd.target or "", "direction": cmd.direction or "down"}}
    if cmd.intent == "press_key":
        return {"tool": "press_key", "args": {"window": cmd.target or "", "key": cmd.key or ""}}
    if cmd.intent == "browser_key":
        return {"tool": "press_key", "args": {"window": "browser", "key": cmd.key or ""}}
    numbers = cmd.numbers or []
    if cmd.intent == "move_window" and len(numbers) >= 2:
        return {"tool": "drag", "args": {"window": cmd.target or "", "toX": numbers[0], "toY": numbers[1]}}
    if cmd.intent == "resize_window" and len(numbers) >= 2:
        return {"tool": "resize", "args": {"window": cmd.target or "", "width": numbers[0], "height": numbers[1]}}
    if cmd.intent == "set_window_frame" and len(numbers) >= 4:
        return {"tool": "set_window_frame", "args": {"window": cmd.target or "", **dict(zip(("x", "y", "width", "height"), numbers))}}
    if cmd.intent == "type_text":
        return {"tool": "type_text", "args": {"window": cmd.target or "", "text": cmd.text or ""}}
    return None


class FinalAnswer(RuntimeError):
    """Why a command can't be done, when no agent could do better."""


class HeuristicAgentPlanner:
    """Executes simple and compound deterministic desktop commands instantaneously without invoking an LLM."""

    def __init__(self, desktop: DesktopService, clock: Any = time.monotonic) -> None:
        self._desktop = desktop
        self._clock = clock
        self._last: tuple[HeuristicCommand, float] | None = None

    @staticmethod
    def _repeatable(cmd: HeuristicCommand) -> bool:
        """Only what is harmless to do twice: a scroll, a volume step, a skip, or the next tab."""
        return (
            cmd.intent in ("scroll", "volume")
            or (cmd.intent == "music_control" and cmd.action in ("next", "previous"))
            or (cmd.intent == "browser_key" and cmd.key in ("ctrl+Tab", "ctrl+shift+Tab"))
        )

    def _again(self, cmd: HeuristicCommand) -> HeuristicCommand:
        """What "again" or "a little more" means: the last thing that can be repeated, if it was just now."""
        if self._last is None or self._clock() - self._last[1] > REPEAT_SECONDS:
            raise FinalAnswer(NOTHING_TO_REPEAT)
        before = self._last[0]
        if cmd.action != "half":
            return before
        if before.intent == "scroll":
            return replace(before, numbers=[max(0.5, (before.numbers or [1.0])[0] / 2)])
        return before

    def can_handle_fast_path(self, prompt: str) -> bool:
        return parse_single_command(prompt) is not None or parse_compound_commands(prompt) is not None

    def run(
        self,
        prompt: str,
        selected_window: str | None = None,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        single = parse_single_command(prompt)
        commands = [single] if single is not None else parse_compound_commands(prompt)
        if not commands:
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "failed",
                "summary": "Prompt requires full agent planning rather than the instant fast path.",
                "steps": [],
                "warnings": [],
                "suggestedActions": [],
            }

        session = self._desktop.cursor.begin_run(cursor)
        cid = session["id"]
        steps: list[dict[str, Any]] = []
        summaries: list[str] = []
        active_selected = selected_window
        try:
            for cmd in commands:
                if cmd.intent == "repeat":
                    cmd = self._again(cmd)
                summary = self._execute(cmd, selected_window=active_selected, cursor=cursor, cid=cid, steps=steps)
                summaries.append(summary)
                # "again" means the last thing done, so anything that can't be repeated makes Doji forget.
                self._last = (cmd, self._clock()) if self._repeatable(cmd) else None
                # Carry forward any window opened/focused in an earlier clause for deictic follow-ups ("maximize it").
                if steps and steps[-1].get("targetWindow"):
                    active_selected = str(steps[-1]["targetWindow"])
            final_summary = " ".join(s for s in summaries if s) if len(summaries) > 1 else summaries[0]
            self._desktop.cursor.finish_run(cid, ok=True, summary=final_summary)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "status": "completed",
                "summary": final_summary,
                "steps": steps,
                "warnings": [],
                "suggestedActions": [],
            }
        except Exception as exc:
            msg = str(exc)
            steps.append({"index": len(steps) + 1, "tool": cmd.intent, "ok": False, "summary": msg, "targetWindow": None, "request": "", "responsePreview": msg})
            if not (cancelled := self._desktop.gate.said_no()):
                self._desktop.cursor.failure(cid, msg)
            self._desktop.cursor.finish_run(cid, ok=False, summary=msg, cancelled=cancelled)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "failed",
                "summary": msg,
                "steps": steps,
                "warnings": [msg],
                "suggestedActions": [],
                # No agent could do better than this answer, so it is not handed on.
                **({"final": True} if isinstance(exc, FinalAnswer) else {}),
            }

    def _takes_text(self, window_id: str) -> bool:
        """Typing into whatever has the focus needs proof that it is a place for text."""
        try:
            return bool(self._desktop.focus_takes_text(window_id))
        except Exception:
            return False

    def _resolve_target_window(self, target: str | None, selected_window: str | None) -> str:
        if target and target.lower() not in self.DEICTIC:
            return self._desktop.hyprland.resolve_window(target)["windowID"]
        if selected_window:
            return self._desktop.hyprland.resolve_window(selected_window)["windowID"]
        return self._desktop.hyprland.resolve_window("")["windowID"]

    def _private_mode(self, cmd: HeuristicCommand, selected_window: str | None) -> str:
        privacy = self._desktop.privacy
        if cmd.action == "off":
            if not privacy.app():
                return "Private mode was already off."
            privacy.save("")
            return "Private mode is off. The agent sees every window again."
        target = _thing(cmd.target or "")
        try:
            window = self._resolve_target_window(target, selected_window)
            if not self._target_names_app(target, window):
                raise KeyError(target)  # only a title with that word in it
            name = privacy.share(window)
        except KeyError:
            raise FinalAnswer(OPEN_IT_FIRST) from None
        return f"Private mode is on. The agent only sees {name}."

    DEICTIC = ("the selected window", "selected window", "this window", "current window", "window", "the window", "this", "it", "this app", "current app")

    def _target_names_app(self, target: str | None, window_id: str) -> bool:
        """True when the target is deictic ('this window') or names the resolved window's app class/alias."""
        if not target or target.lower() in self.DEICTIC:
            return True
        want = normalize_agent_text(target).removeprefix("the ").strip()
        cls = normalize_agent_text(window_id.split(":")[1] if window_id.count(":") >= 2 else window_id)
        if want and (want in cls or cls in want):
            return True
        aliases = [normalize_agent_text(a) for a in APP_ALIASES.get(want, [])]
        return any(a and (a in cls or cls in a) for a in aliases)

    @staticmethod
    def _checked(result: dict[str, Any]) -> dict[str, Any]:
        """A step that failed, or that the user or Doji refused, ends the command."""
        if result.get("ok") is False:
            raise RuntimeError(str(result.get("summary") or "That didn't work."))
        return result

    def _execute(
        self,
        cmd: HeuristicCommand,
        *,
        selected_window: str | None,
        cursor: dict[str, Any] | None,
        cid: str,
        steps: list[dict[str, Any]],
    ) -> str:
        if cmd.intent == "music_control":
            self._desktop.cursor.status(cid, "Step 1: Controlling music...")
            res = self._checked(self._desktop.music_control(cmd.action or "playPause"))
            steps.append({"index": 1, "tool": "music_control", "ok": True, "summary": res["summary"], "targetWindow": None, "request": f"action={cmd.action}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "private_mode":
            summary = self._private_mode(cmd, selected_window)
            steps.append({"index": 1, "tool": "private_mode", "ok": True, "summary": summary, "targetWindow": None, "request": f"action={cmd.action}", "responsePreview": summary})
            return summary

        if cmd.intent == "volume":
            amount = int((cmd.numbers or [5.0])[0])
            self._desktop.cursor.status(cid, "Step 1: Adjusting volume...")
            res = self._checked(self._desktop.volume_control(cmd.action or "get", amount=amount))
            steps.append({"index": 1, "tool": "volume_control", "ok": True, "summary": res["summary"], "targetWindow": None, "request": f"action={cmd.action}, amount={amount}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "switch_workspace":
            self._desktop.cursor.status(cid, f"Step 1: Switching to workspace {cmd.target}...")
            res = self._checked(self._desktop.switch_workspace(cmd.target or ""))
            steps.append({"index": 1, "tool": "switch_workspace", "ok": True, "summary": res["summary"], "targetWindow": None, "request": f"workspace={cmd.target}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "move_to_workspace":
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, f"Step 1: Moving window to workspace {cmd.text}...")
            res = self._checked(self._desktop.move_to_workspace(wid, cmd.text or "", follow=cmd.action == "follow", cursor=cursor))
            steps.append({"index": 1, "tool": "move_to_workspace", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"workspace={cmd.text}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "close_window":
            wid = self._resolve_target_window(cmd.target, selected_window)
            if not self._target_names_app(cmd.target, wid):
                # Only a title-substring match: closing could hit the wrong window and lose work.
                # Raise so the coding agent (which can look at the screen) decides instead.
                raise RuntimeError(f"'{cmd.target}' did not clearly match a running app; not closing anything blindly.")
            self._desktop.cursor.status(cid, f"Step 1: Closing {cmd.target or 'window'}...")
            res = self._checked(self._desktop.close_window(wid, cursor=cursor))
            steps.append({"index": 1, "tool": "close_window", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"window={wid}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "fullscreen":
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, "Step 1: Toggling fullscreen...")
            res = self._checked(self._desktop.toggle_fullscreen(wid, mode=cmd.action or "maximized", cursor=cursor))
            steps.append({"index": 1, "tool": "toggle_fullscreen", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"mode={cmd.action}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "omarchy_action":
            self._desktop.cursor.status(cid, f"Step 1: Running {cmd.action}...")
            res = self._checked(self._desktop.trigger_omarchy_action(cmd.action or "spotlight"))
            steps.append({"index": 1, "tool": "omarchy_action", "ok": True, "summary": res["summary"], "targetWindow": None, "request": f"action={cmd.action}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "browser_key":
            self._desktop.cursor.status(cid, f"Step 1: Pressing {cmd.key} in browser...")
            opened = self._desktop.open_app("browser")
            windows = opened.get("windows") or []
            if not windows:
                raise RuntimeError("Could not find or launch a browser window.")
            wid = windows[0]["windowID"]
            res = self._checked(self._desktop.press_key(wid, cmd.key or "", cursor=cursor))
            steps.append({"index": 1, "tool": "press_key", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"key={cmd.key}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "open_file":
            self._desktop.cursor.status(cid, f"Step 1: Opening {cmd.target}...")
            res = self._checked(self._desktop.open_file(cmd.target or ""))
            steps.append({"index": 1, "tool": "open_file", "ok": True, "summary": res["summary"], "request": f"path={cmd.target}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "open_url":
            self._desktop.cursor.status(cid, f"Step 1: Opening {cmd.target}...")
            res = self._checked(self._desktop.open_url(cmd.target or "", browser=cmd.browser, cursor=cursor, new_tab=cmd.new_tab))
            steps.append({"index": 1, "tool": "open_url", "ok": True, "summary": res["summary"], "targetWindow": res.get("windowID"), "request": f"url={cmd.target}, browser={cmd.browser}, newTab={cmd.new_tab}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "search_web":
            self._desktop.cursor.status(cid, f"Step 1: Searching {cmd.text}...")
            res = self._checked(self._desktop.search_web(cmd.text or "", browser=cmd.browser, cursor=cursor, new_tab=cmd.new_tab))
            steps.append({"index": 1, "tool": "search_web", "ok": True, "summary": res["summary"], "targetWindow": res.get("windowID"), "request": f"query={cmd.text}, browser={cmd.browser}, newTab={cmd.new_tab}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "search_site":
            self._desktop.cursor.status(cid, f"Step {len(steps) + 1}: Searching {cmd.site}...")
            res = self._checked(self._desktop.search_site(cmd.site or "YouTube", cmd.text or "", browser=cmd.browser, cursor=cursor, new_tab=cmd.new_tab))
            steps.append({"index": len(steps) + 1, "tool": "search_site", "ok": True, "summary": res["summary"], "targetWindow": res.get("windowID"), "request": f"site={cmd.site}, query={cmd.text}, browser={cmd.browser}, newTab={cmd.new_tab}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "play_youtube":
            self._desktop.cursor.status(cid, f"Step {len(steps) + 1}: Playing on YouTube...")
            res = self._checked(self._desktop.play_youtube(cmd.text or "", browser=cmd.browser, cursor=cursor, new_tab=cmd.new_tab))
            steps.append({"index": len(steps) + 1, "tool": "play_youtube", "ok": True, "summary": res["summary"], "targetWindow": res.get("windowID"), "request": f"query={cmd.text}, browser={cmd.browser}, newTab={cmd.new_tab}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "open_app":
            self._desktop.cursor.status(cid, f"Step 1: Opening {cmd.target}...")
            res = self._checked(self._desktop.open_app(cmd.target or ""))
            summary = f"Opened {res.get('appName') or cmd.target}."
            win_id = (res.get("windows") or [{}])[0].get("windowID")
            steps.append({"index": 1, "tool": "open_app", "ok": True, "summary": summary, "targetWindow": win_id, "request": f"app={cmd.target}", "responsePreview": summary})
            if win_id:
                self._desktop.highlight_window(win_id, cursor=cursor, hold_seconds=0.9)
            return summary

        if cmd.intent == "highlight_window":
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, f"Step 1: Showing {cmd.target or 'window'}...")
            res = self._checked(self._desktop.highlight_window(wid, cursor=cursor))
            summary = f"Highlighted {res['window']['title']}."
            steps.append({"index": 1, "tool": "highlight_window", "ok": True, "summary": summary, "targetWindow": wid, "request": f"window={wid}", "responsePreview": summary})
            return summary

        if cmd.intent == "fetch_window":
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, "Step 1: Fetching window...")
            res = self._checked(self._desktop.fetch_window(wid, cursor=cursor))
            summary = f"Brought {res['window']['title']} to your cursor."
            steps.append({"index": 1, "tool": "fetch_window", "ok": True, "summary": summary, "targetWindow": wid, "request": f"window={wid}", "responsePreview": summary})
            return summary

        if cmd.intent == "move_window" and cmd.numbers and len(cmd.numbers) >= 2:
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, "Step 1: Moving window...")
            res = self._checked(self._desktop.drag_window(wid, cmd.numbers[0], cmd.numbers[1], cursor=cursor))
            summary = f"Moved {res['window']['title']} to ({int(cmd.numbers[0])}, {int(cmd.numbers[1])})."
            steps.append({"index": 1, "tool": "drag", "ok": True, "summary": summary, "targetWindow": wid, "request": f"to=({cmd.numbers[0]}, {cmd.numbers[1]})", "responsePreview": summary})
            return summary

        if cmd.intent == "resize_window" and cmd.numbers and len(cmd.numbers) >= 2:
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, "Step 1: Resizing window...")
            res = self._checked(self._desktop.resize_window(wid, "bottomRight", cmd.numbers[0], cmd.numbers[1], cursor=cursor))
            summary = f"Resized {res['window']['title']} to {int(cmd.numbers[0])}x{int(cmd.numbers[1])}."
            steps.append({"index": 1, "tool": "resize", "ok": True, "summary": summary, "targetWindow": wid, "request": f"size=({cmd.numbers[0]}, {cmd.numbers[1]})", "responsePreview": summary})
            return summary

        if cmd.intent == "set_window_frame" and cmd.numbers and len(cmd.numbers) >= 4:
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, "Step 1: Arranging window...")
            x, y, w, h = cmd.numbers[:4]
            res = self._checked(self._desktop.set_window_frame(wid, x, y, w, h, cursor=cursor))
            summary = f"Set frame of {res['window']['title']} to ({int(x)}, {int(y)}, {int(w)}x{int(h)})."
            steps.append({"index": 1, "tool": "set_window_frame", "ok": True, "summary": summary, "targetWindow": wid, "request": f"frame=({x},{y},{w},{h})", "responsePreview": summary})
            return summary

        if cmd.intent == "scroll":
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, f"Step 1: Scrolling {cmd.direction}...")
            pages = (cmd.numbers or [1.0])[0]
            res = self._checked(self._desktop.scroll(wid, direction=cmd.direction or "down", pages=pages, cursor=cursor))
            steps.append({"index": 1, "tool": "scroll", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"direction={cmd.direction}, pages={pages}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "press_key":
            wid = self._resolve_target_window(cmd.target, selected_window)
            self._desktop.cursor.status(cid, f"Step 1: Pressing {cmd.key}...")
            res = self._checked(self._desktop.press_key(wid, cmd.key or "", cursor=cursor))
            steps.append({"index": 1, "tool": "press_key", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"key={cmd.key}", "responsePreview": res["summary"]})
            return str(res["summary"])

        if cmd.intent == "type_text":
            wid = self._resolve_target_window(cmd.target, selected_window)
            if cmd.target is None and not self._takes_text(wid):
                # A web page can answer letters with shortcuts: Gmail archives and labels, for one.
                raise RuntimeError(BLIND_TYPING)
            self._desktop.cursor.status(cid, "Step 1: Typing...")
            res = self._checked(self._desktop.type_text(wid, cmd.text or "", cursor=cursor))
            steps.append({"index": 1, "tool": "type_text", "ok": True, "summary": res["summary"], "targetWindow": wid, "request": f"textLength={len(cmd.text or '')}", "responsePreview": res["summary"]})
            return str(res["summary"])

        raise RuntimeError(f"Unsupported heuristic intent: {cmd.intent}")
