"""What Doji doesn't do, asks about first, or leaves to the user, whoever wants the step.

action_log.py asks here before every desktop action: for built-in commands, skills, the fast
engine, and coding agents calling over HTTP alike. Four answers besides "go ahead":

- refuse: nobody gets this, such as deleting a home folder, or typing while the screen is locked.
- ask: the user decides on a card. "Never" rules of prompts/SAFETY.md are asked about in every
  mode, unless the user's own words named the command. Sending, buying and deleting for good are
  asked about in every mode except "unrestricted".
- hand over: the user does it themselves, such as typing a password.
- check: it may send something, but only the agent can tell. It is told once to ask the user, and
  may repeat the step when nothing is sent.

What can't be read by code (most buttons on web pages) depends on the agent: the prompts tell it to
ask first, and the fast engine's steps have a field for the question.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .branding import IS_MAC
from .linux.terminals import Terminal, look_inside
from .run_gate import DONE, ENDED, LATE, NO, NOBODY, STILL_PAUSED, STOPPED, WAITING, YES, RunGate
from .shell_commands import Danger, inspect, secret_path

UNRESTRICTED, CAREFUL = "unrestricted", "confirm_destructive"

CANCELLED = "Cancelled. You said no."
SAID_NO = "The user said no. Don't do it and don't look for another way. Finish now and say what was left undone."
NO_ANSWER = "Nobody answered the question, so this was not done. Don't look for another way. Finish now and say what waits for the user."
KEEP_WAITING = "The user hasn't answered yet. Repeat exactly the same step to go on waiting."
LOOK_AND_DO = "The user said yes, but the screen changed meanwhile. Look at it and do the step now; they won't be asked again."
USER_DID_IT = "The user did this step themselves. Look at the screen again, then carry on with the task."
LOCKED = "The screen is locked, so Doji can't use the mouse or the keyboard."
UNKNOWN_COMMAND = "Doji can't see which earlier command this would run. Type the command instead."

# A yes given through ask_user() or a step's own question covers the next step for this long.
YES_SECONDS = 60.0
# A step that was sent back once may be repeated for this long.
REPEAT_SECONDS = 180.0
# The system menu counts as open for this long after Doji opened it.
SYSTEM_MENU_SECONDS = 120.0

_MOUSE = {"click", "mouse_down", "mouse_up", "pointer_drag", "move_mouse", "scroll"}
_KEYBOARD = {"type_text", "clear_and_type", "press_key", "type_in_terminal", "find_in_app"}
_TYPING = {"type_text", "clear_and_type", "type_in_terminal"}

_PASSWORD_WINDOW = re.compile(
    r"pinentry|gcr-prompter|polkit|policykit|kwallet|askpass|keepass|1password|bitwarden|enpass|proton-?pass|lastpass|dashlane|keychain access|^passwords$", re.IGNORECASE)
_PASSWORD_TITLE = re.compile(
    r"\b(?:authentication required|unlock (?:login )?(?:keyring|collection)|enter (?:your )?(?:password|passphrase|pin)|passphrase)\b", re.IGNORECASE)
_MESSENGERS = re.compile(
    r"slack|discord|vesktop|webcord|telegram|whatsapp|signal|element|fractal|cinny|teams|messenger|caprine|beeper|ferdium|mattermost|"
    r"thunderbird|betterbird|evolution|geary|mailspring|viber|wechat|dino|gajim|hexchat|messages\.google|mail\.google|hey\.com|instagram|^(?:messages|mail|outlook|microsoft outlook|spark|line)$", re.IGNORECASE)
_MESSENGER_TITLE = re.compile(
    r"\b(?:WhatsApp|Messenger|Slack|Discord|Telegram|Signal|Gmail|Outlook|Proton Mail|Yahoo Mail|Microsoft Teams|Google Chat|Google Messages|"
    r"Instagram|Viber|New message|Compose|Write:)", re.IGNORECASE)
_BROWSERS = re.compile(r"chrom|safari|\barc\b|orion|firefox|edge|brave|zen|vivaldi|opera|librewolf|helium|epiphany|falkon|qutebrowser", re.IGNORECASE)
_CHECKOUT = re.compile(r"\b(?:check ?out|payment|place (?:your )?order|review (?:your )?order|order review|confirm (?:your )?(?:order|purchase))\b", re.IGNORECASE)
_EDITORS = re.compile(r"code|cursor|zed|jetbrains|sublime|windsurf|kate|gedit", re.IGNORECASE)
_FILE_MANAGERS = re.compile(r"finder|nautilus|thunar|dolphin|nemo|pcmanfm|flea|caja|files", re.IGNORECASE)

_PRESSABLE = {"push button", "button", "menu item", "link", "toggle button", "split button"}
_SENDS = re.compile(r"^(?:send(?:\b.*)?|post(?: (?:now|reply|comment))?|publish(?: now)?|tweet|submit(?:\b.*)?|share now|ipadala|i-post)$", re.IGNORECASE)
_BUYS = re.compile(
    r"^(?:buy(?:\b.*)?|place (?:your )?order|order now|pay(?: now|\W.*)?|purchase|confirm (?:purchase|payment|order)|complete (?:purchase|order)|"
    r"subscribe(?: now)?|donate(?: now)?|transfer(?: now)?|bilhin|bayaran)$", re.IGNORECASE)
_DELETES = re.compile(
    r"^(?:delete(?:\b.*)?|permanently delete|empty (?:the )?(?:trash|bin|wastebasket)|erase(?:\b.*)?|format|wipe|burahin)$", re.IGNORECASE)
_POWERS = re.compile(r"^(?:power off|shut ?down|turn off|restart|reboot|log ?out|sign out)$", re.IGNORECASE)
_POWER_WORDS = re.compile(r"shut|power|reboot|restart|log ?out|sign ?out|hibernat|reinstall|uninstall|remove|reset", re.IGNORECASE)

_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_CARD_START = re.compile(r"^(?:4|5[1-5]|2[2-7]|3[47]|6(?:011|4|5)|35|62)")
_TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|"
    r"glpat-[\w-]{18,}|npm_[A-Za-z0-9]{30,}|eyJ[\w-]{15,}\.eyJ[\w-]{15,}\.[\w-]+)|-----BEGIN [A-Z ]*PRIVATE KEY-----")
_ABOUT_SECRETS = re.compile(r"\b(?:api|key|keys|token|tokens|secret|secrets|credentials?|password|card)\b", re.IGNORECASE)

_RETURN = {"return", "enter", "kp_enter"}
# In a shell these bring back an earlier command, which Doji can't read.
_HISTORY = {"up", "down", "ctrl+p", "ctrl+n", "ctrl+r"}
_PASTE = {"ctrl+shift+v", "shift+insert", "ctrl+v"}
_EMPTIES = {"ctrl+c", "ctrl+u", "ctrl+d", "escape"}
_EARLIER = "\0"  # stands for a command from the history in what was typed

# What a question or a button is about, by its words.
_ABOUT = {
    "send": re.compile(r"\b(?:send|post|publish|tweet|reply|submit|share|forward|message|ipadala|i-post)\b", re.IGNORECASE),
    "buy": re.compile(r"\b(?:buy|order|pay|purchase|book|subscribe|donate|transfer|checkout|bilhin|bayaran)\b", re.IGNORECASE),
    "delete": re.compile(r"\b(?:delete|erase|empty|remove|wipe|format|overwrite|replace|burahin)\b", re.IGNORECASE),
    "power": re.compile(r"\b(?:shut ?down|turn off|power off|restart|reboot|log ?out|sign ?out)\b", re.IGNORECASE),
    "close": re.compile(r"\b(?:close|quit|exit)\b", re.IGNORECASE),
}

# The first word of a question -> what the button says.
_YES_LABELS = {
    "send": "Send", "post": "Post", "publish": "Publish", "reply": "Reply", "submit": "Submit", "share": "Share", "buy": "Buy", "order": "Order",
    "pay": "Pay", "book": "Book", "subscribe": "Subscribe", "donate": "Donate", "transfer": "Transfer", "delete": "Delete", "erase": "Erase",
    "empty": "Empty", "remove": "Remove", "uninstall": "Uninstall", "overwrite": "Overwrite", "replace": "Replace", "restart": "Restart",
    "reboot": "Restart", "run": "Run", "install": "Install", "close": "Close", "move": "Move", "change": "Change", "open": "Open",
}


# In Finder: delete at once, and empty the trash, with and without asking.
_EMPTIES_TRASH = {f"ctrl+{held}{key}" for held in ("alt+", "shift+", "alt+shift+", "shift+alt+") for key in ("backspace", "delete")}


def _as_ctrl(name: str) -> str:
    """Command on a Mac is what Control is elsewhere, so the rules need only one name."""
    held = name.split("+")
    return "+".join(dict.fromkeys("ctrl" if h in ("cmd", "command", "super", "meta") else "alt" if h in ("option", "opt") else h for h in held[:-1])) + ("+" if len(held) > 1 else "") + held[-1]


@dataclass(frozen=True)
class Verdict:
    """What to do instead of going ahead."""

    kind: str  # refuse, ask, hand_over, check
    text: str
    detail: str = ""
    yes: str = "Yes"
    always: bool = False  # a "never" rule: also asked in unrestricted mode, unless the request names it
    about: str = ""  # a key of _ABOUT: a yes to the agent's own question covers only the same kind of thing


@dataclass
class _Yes:
    """What the user said yes to when the agent asked, until a step uses it up."""

    question: str
    text: str  # the question with its details
    until: float
    clicks_left: int = 2  # one to get to the right place, one to do it


def yes_label(question: str) -> str:
    """The button for a question: its own verb when that is clear, so nobody has to read "Yes" twice."""
    words = [w for w in re.findall(r"[a-z]+", question.lower()) if w not in ("permanently", "really", "please", "now")][:4]
    if not words:
        return "Yes"
    if words[:2] in (["shut", "down"], ["turn", "off"], ["log", "out"], ["sign", "out"], ["throw", "away"]):
        return " ".join(words[:2]).capitalize()
    if words[0] == "place" and "order" in words:
        return "Order"
    return _YES_LABELS.get(words[0], "Yes")


def _about(question: str) -> set[str]:
    """What saying yes to a question allows: its first verb, or else whatever it mentions."""
    start = re.sub(r"^(?:permanently|really|please)\s+", "", " ".join(question.split()[:3]), flags=re.IGNORECASE)
    first = {kind for kind, words in _ABOUT.items() if words.match(start)}
    return first or {kind for kind, words in _ABOUT.items() if words.search(question)}


def _squeezed(text: str) -> str:
    return " ".join(text.split()).lower()


def _shortened(text: str, most: int = 2000) -> str:
    """What the card shows. It scrolls, but nobody reads pages; and nothing is left out silently."""
    text = text.strip()
    return text if len(text) <= most else f"{text[:most]}… ({len(text) - most} more characters)"


def _card_number(text: str) -> bool:
    for found in _CARD.findall(text):
        digits = re.sub(r"\D", "", found)
        total = sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(reversed(digits)))
        if total % 10 == 0 and _CARD_START.match(digits):
            return True
    return False


class Guard:
    """Judges each step and, when needed, waits for the user. One for the whole daemon."""

    def __init__(
        self,
        desktop: Any,
        gate: RunGate,
        *,
        safety_mode: Callable[[], str] = lambda: "auto_with_guardrails",
        clock: Callable[[], float] = time.monotonic,
        terminal: Callable[[int], Terminal] = look_inside,
    ) -> None:
        self._desktop = desktop
        self._gate = gate
        self._safety_mode = safety_mode
        self._clock = clock
        self._terminal = terminal
        self._lock = threading.RLock()
        self._typed: dict[str, str] = {}  # what was typed since the last Return, per terminal ("menu" for launchers)
        self._clipboard = ""
        self._system_menu_at = float("-inf")
        self._yes: _Yes | None = None
        self._sent_back: dict[str, float] = {}

    # -- what action_log.py calls -----------------------------------------------------

    def review(self, tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
        """None to go ahead. Otherwise wait for the user, or answer why the step isn't done."""
        verdict = self._judge(tool, args)
        if verdict is None:
            self._spend_yes(tool, args)
        elif not self._settled(verdict, tool, args):
            stop = self._carry_out(verdict, tool, args)
            if stop is not None:
                return stop
        self._note(tool, args)
        return None

    def _carry_out(self, verdict: Verdict, tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
        run = self._gate.current()
        fixed = run is not None and not run.can_look  # a built-in command or skill: nobody to talk to
        if verdict.kind == "refuse":
            return self._decline(verdict.text, verdict.text + " Don't look for another way; tell the user.")
        if verdict.kind == "hand_over":
            return self._hand_over(verdict, fixed)
        if verdict.kind == "check":
            if not fixed:
                how = "put your question for them in `confirm`" if run is not None else "ask them with ask_user, then repeat the step"
                return {"ok": False, "blocked": True, "summary": (
                    f"Not done yet: {verdict.text} Doji asks the user before it sends, posts or buys anything. If this step does that, {how}. "
                    "If it doesn't (a search, a new line, filling in a field), repeat exactly the same step.")}
            verdict = Verdict("ask", f"{verdict.text} Go on?", verdict.detail, "Go on")
        before = self._window("")
        answer = self._gate.ask(verdict.text, detail=verdict.detail, yes=verdict.yes)
        if answer == YES:
            return self._after_yes(verdict, tool, args, before, fixed)
        return self._not_yes(answer, verdict.text)

    def _after_yes(self, verdict: Verdict, tool: str, args: dict[str, Any], before: dict[str, Any] | None, fixed: bool) -> dict[str, Any] | None:
        """The card had the keyboard and perhaps the mouse: go back to where things were."""
        if before is not None:
            try:
                self._desktop.hyprland.focus_window(before["windowID"])
            except (LookupError, RuntimeError, OSError):
                pass
        after = self._window("")
        same = (before or {}).get("windowID") == (after or {}).get("windowID") and self._judge(tool, args) == verdict
        if same or fixed:
            return None
        self._said_yes(verdict.text, verdict.detail)
        return {"ok": False, "blocked": True, "summary": LOOK_AND_DO}

    def _not_yes(self, answer: str, question: str) -> dict[str, Any]:
        if answer == ENDED:
            return {"ok": False, "blocked": True, "summary": STOPPED}
        if answer == WAITING:
            return {"ok": False, "blocked": True, "waiting": True, "summary": KEEP_WAITING}
        if answer == LATE:
            return self._decline(f"Nobody answered, so this wasn't done: {question}", NO_ANSWER)
        return self._decline(CANCELLED, SAID_NO)

    def _decline(self, for_user: str, for_agent: str) -> dict[str, Any]:
        run = self._gate.current()
        if run is not None:
            run.declined, run.said_no = for_user, for_user == CANCELLED
        return {"ok": False, "blocked": True, "declined": True, "summary": for_user if run is not None and not run.can_look else for_agent}

    def _hand_over(self, verdict: Verdict, fixed: bool) -> dict[str, Any]:
        done = self._gate.hand_over(verdict.text)
        if done == DONE:
            # A built-in command or skill goes on with its next step.
            return {"ok": True, "summary": "You did this step yourself."} if fixed else {"ok": False, "blocked": True, "summary": USER_DID_IT}
        if done == WAITING:
            return {"ok": False, "blocked": True, "summary": STILL_PAUSED}
        if done == ENDED:
            return {"ok": False, "blocked": True, "summary": STOPPED}
        assert done == NOBODY
        needs = verdict.text.split(". ")[0] + "."
        return self._decline(f"{needs} Nobody was there to type it.", f"{needs} Only the user may type that, and nobody is there. Finish now and say so.")

    # -- when no question is needed -------------------------------------------------------

    def _mode(self) -> str:
        owner = self._gate.owner()
        return CAREFUL if owner is not None and owner.unattended else self._safety_mode()

    def _settled(self, verdict: Verdict, tool: str, args: dict[str, Any]) -> bool:
        """True when the user has already said yes, or lets Doji act without asking."""
        if verdict.kind not in ("ask", "check"):
            return False
        run = self._gate.current()
        if run is not None and run.approved:
            return True  # they saw these exact steps
        if verdict.always:
            owner = self._gate.owner()
            asked = _squeezed(owner.request) if owner is not None else ""
            return bool(verdict.detail) and (_squeezed(verdict.detail) in asked or self._take_yes(verdict))
        if self._mode() == UNRESTRICTED or self._take_yes(verdict):
            return True
        if verdict.kind == "check":
            key = repr((tool, sorted((k, v) for k, v in args.items() if k != "cursor")))
            now = self._clock()
            with self._lock:
                self._sent_back = {k: until for k, until in self._sent_back.items() if until > now}
                if self._sent_back.pop(key, None) is not None:
                    return True
                if run is None or run.can_look:
                    self._sent_back[key] = now + REPEAT_SECONDS
        return False

    def _said_yes(self, question: str, detail: str = "") -> None:
        with self._lock:
            self._yes = _Yes(question, _squeezed(f"{question} {detail}"), self._clock() + YES_SECONDS)

    def _open_yes(self) -> _Yes | None:
        with self._lock:
            return self._yes if self._yes is not None and self._yes.until > self._clock() else None

    def _take_yes(self, verdict: Verdict) -> bool:
        """Use up the user's last yes, if it was about this: the same text, or the same kind of thing."""
        with self._lock:
            said = self._open_yes()
            if said is None:
                return False
            same = (verdict.detail and _squeezed(verdict.detail) in said.text) or verdict.text == said.question
            if not same and (verdict.always or verdict.about not in _about(said.question)):
                return False
            self._yes = None
            return True

    def _spend_yes(self, tool: str, a: dict[str, Any]) -> None:
        """A step that Doji can't judge goes ahead; it may well be the one the user said yes to."""
        with self._lock:
            if self._yes is None:
                return
            if tool in ("click", "mouse_down", "perform_secondary_action"):
                self._yes.clicks_left -= 1
            elif a.get("submit") or (tool == "press_key" and str(a.get("key") or "").lower().rsplit("+", 1)[-1] in _RETURN | {"delete"}):
                self._yes.clicks_left = 0
            if self._yes.clicks_left <= 0:
                self._yes = None

    def forget_yes(self) -> None:
        """The step the user said yes to is done."""
        with self._lock:
            self._yes = None

    # -- questions the agent asks itself ----------------------------------------------------

    def ask_user(self, question: str, detail: str = "") -> tuple[str, str]:
        """Ask for the agent. Returns the answer and what to tell the agent."""
        question, detail = " ".join(question.split())[:300], _shortened(detail)
        if self._mode() == UNRESTRICTED:
            return YES, "The user lets Doji act without asking. Go on."
        said = self._open_yes()
        if said is not None and re.findall(r"\w+", said.text) == re.findall(r"\w+", f"{question} {detail}".lower()):
            return YES, "The user said yes to this a moment ago. Do it now."
        answer = self._gate.ask(question, detail=detail, yes=yes_label(question))
        if answer == YES:
            self._said_yes(question, detail)
            return YES, "The user said yes. Do exactly that, nothing more."
        if answer in (NO, LATE):
            self._decline(CANCELLED if answer == NO else f"Nobody answered, so this wasn't done: {question}", "")
        return answer, {NO: SAID_NO, LATE: NO_ANSWER, WAITING: KEEP_WAITING, ENDED: STOPPED}[answer]

    def review_command(self, command: str, folder: str | None = None) -> dict[str, Any]:
        """For guard_hook.py: may a coding agent run this shell command itself?"""
        danger = inspect(command, folder)
        verdict = self._shell_verdict(danger, command) if danger is not None else None
        if verdict is None or self._settled(verdict, "shell", {"command": command}):
            return {"ok": True, "allow": True, "summary": ""}
        if verdict.kind == "refuse":
            return {"ok": True, "allow": False, "summary": verdict.text + " Don't look for another way; tell the user."}
        answer = self._gate.ask(verdict.text, detail=verdict.detail, yes=verdict.yes)
        if answer == YES:
            return {"ok": True, "allow": True, "summary": ""}
        return {"ok": True, "allow": False, "waiting": answer == WAITING, "summary": str(self._not_yes(answer, verdict.text)["summary"])}

    # -- judging ------------------------------------------------------------------------------

    def _judge(self, tool: str, a: dict[str, Any]) -> Verdict | None:
        if tool in _MOUSE | _KEYBOARD | {"set_value", "perform_secondary_action"} and self._locked():
            return Verdict("refuse", LOCKED)
        if tool in _TYPING or tool == "set_value":
            return self._judge_typing(tool, a)
        if tool == "press_key":
            return self._judge_key(self._window(a.get("window_ref")), str(a.get("key") or ""))
        if tool in ("click", "mouse_down", "perform_secondary_action"):
            return self._judge_press(tool, a)
        if tool in ("open_file", "open_url"):
            path = str(a.get("path") or a.get("url") or "")
            if path.lower().startswith("javascript:"):
                return Verdict("refuse", "Doji doesn't run scripts through a page's address.")
            if (tool == "open_file" or path.startswith("file:")) and secret_path(path) and not self._names(path):
                return Verdict("ask", "Open a file that holds passwords or keys?", path, "Open", always=True)
        if tool == "close_window" and self._mode() == CAREFUL and not self._fixed():
            window = self._window(a.get("window_ref")) or {}
            return Verdict("ask", f"Close {window.get('title') or 'this window'}?", "", "Close", about="close")
        return None

    def _judge_typing(self, tool: str, a: dict[str, Any]) -> Verdict | None:
        text = str(a.get("text") or a.get("value") or "")
        window = None if tool == "type_in_terminal" else self._window(a.get("window_ref"))
        in_terminal = tool == "type_in_terminal" or self._is_terminal(window)
        mentioned = bool(text) and self._names(text)
        if text and not mentioned:
            if _card_number(text) and not self._asked_about(re.compile(r"\bcard\b", re.IGNORECASE)):
                return Verdict("hand_over", "This needs a card number. Type it yourself, then press Resume.")
            if _TOKEN.search(text) and not self._asked_about(_ABOUT_SECRETS):
                return Verdict("hand_over", "This needs a key or token. Type it yourself, then press Resume.")
            if self._password_wanted(window, a.get("element_index")):
                return Verdict("hand_over", "This needs your password. Type it yourself, then press Resume.")
        submit = bool(a.get("submit")) or (in_terminal and "\n" in text)
        if in_terminal:
            typed = ("" if tool == "clear_and_type" else self._typed.get("terminal", "")) + text
            return self._judge_command(typed, window) if submit else None
        if submit and window is not None and _EDITORS.search(str(window.get("bundleID") or "")) and "\n" not in text.strip():
            return self._shell_verdict(inspect(text), text)  # it may be the editor's own terminal
        return self._judge_return(window, text) if submit else None

    def _judge_key(self, window: dict[str, Any] | None, key: str) -> Verdict | None:
        name = key.strip().lower().replace(" ", "")
        if IS_MAC:
            name = _as_ctrl(name)
            if name in _EMPTIES_TRASH and _FILE_MANAGERS.search(str((window or {}).get("bundleID") or "")):
                return Verdict("ask", "Delete these files for good?", "", "Delete", about="delete")
            if name in ("ctrl+shift+q", "ctrl+alt+shift+q"):
                return Verdict("ask", "Log out? Unsaved work will be lost.", "", "Log out", about="power")
            if name in ("ctrl+shift+d", "ctrl+enter", "ctrl+return") and _MESSENGERS.search(str((window or {}).get("bundleID") or "")):
                return Verdict("check", "This may send a message.", about="send")
        bare = name.rsplit("+", 1)[-1]
        if bare in _RETURN:
            if self._is_terminal(window):
                return self._judge_command(self._typed.get("terminal", ""), window)
            sends_anywhere = name.startswith(("ctrl+", "super+")) and _BROWSERS.search(str((window or {}).get("bundleID") or ""))
            if sends_anywhere and not self._desktop.hyprland.open_menu():
                return Verdict("check", "This may send or post something.", about="send")
            return self._judge_return(window, "")
        if name == "shift+delete" and _FILE_MANAGERS.search(str((window or {}).get("bundleID") or "")):
            return Verdict("ask", "Delete the selected files for good?", "", "Delete", about="delete")
        if name in ("ctrl+alt+delete", "ctrl+alt+del"):
            return Verdict("ask", "Close all windows?", "", "Close all", about="close")
        if name in ("ctrl+q", "alt+f4", "super+w", "super+q") and self._mode() == CAREFUL and not self._fixed():
            return Verdict("ask", f"Close {(window or {}).get('title') or 'this window'}?", "", "Close", about="close")
        return None

    def _judge_return(self, window: dict[str, Any] | None, text: str) -> Verdict | None:
        """Return outside a terminal: it picks from a menu, sends a message, or does nothing much."""
        if self._desktop.hyprland.open_menu():
            return self._judge_menu(text)
        if window is None:
            return None
        app, title = str(window.get("bundleID") or ""), str(window.get("title") or "")
        if _MESSENGERS.search(app) or (_BROWSERS.search(app) and _MESSENGER_TITLE.search(title)):
            return Verdict("check", "This may send a message.", text[:300], about="send")
        return None

    def _judge_menu(self, text: str = "") -> Verdict | None:
        typed = self._typed.get("menu", "") + text
        if self._clock() - self._system_menu_at < SYSTEM_MENU_SECONDS or _POWER_WORDS.search(typed):
            return Verdict("ask", "Choose this in the system menu? It can restart or shut down the computer.", typed, "Go on", about="power")
        return None

    def _judge_press(self, tool: str, a: dict[str, Any]) -> Verdict | None:
        window = self._window_for_click(a)
        element = self._element(tool, window, a)
        name = " ".join(str((element or {}).get("name") or "").split())
        if name and (element or {}).get("role") in _PRESSABLE and not name.endswith(("…", "...")):  # those open a dialog first
            app = str((window or {}).get("title") or (window or {}).get("bundleID") or "this window")[:80]
            if _POWERS.match(name):
                return Verdict("ask", f"Press “{name}”? Unsaved work will be lost.", "", name, about="power")
            about = "send" if _SENDS.match(name) else "buy" if _BUYS.match(name) else "delete" if _DELETES.match(name) else ""
            if about:
                return Verdict("ask", f"Press “{name}” in {app}?", "", name if len(name) <= 18 else "Yes", about=about)
        if self._desktop.hyprland.open_menu():
            return self._judge_menu()
        if window is not None and _BROWSERS.search(str(window.get("bundleID") or "")) and _CHECKOUT.search(str(window.get("title") or "")):
            return Verdict("check", "This is a page where things are paid for.", about="buy")
        return None

    def _judge_command(self, typed: str, window: dict[str, Any] | None) -> Verdict | None:
        inside = self._terminal(int(window.get("pid") or 0)) if window is not None else Terminal()
        if not inside.runs_commands:
            return None  # an editor or another program is in front, not a shell
        if _EARLIER in typed:
            return Verdict("refuse", UNKNOWN_COMMAND) if inside.at_prompt else None
        return self._shell_verdict(inspect(typed), typed.strip())

    def _shell_verdict(self, danger: Danger | None, command: str) -> Verdict | None:
        if danger is None:
            return None
        command = command.strip()
        if danger.kind == "secret" and any(secret_path(w) and self._names(w.strip("\"'")) for w in command.split()):
            return None  # they asked for this very file
        if danger.kind == "never":
            return Verdict("refuse", f"Doji doesn't run this command, because it would {danger.text}. If you want that, run it yourself.", _shortened(command))
        if danger.kind == "doji":
            return Verdict("refuse", "Only the user can answer Doji's questions and change its settings.")
        always = danger.kind in ("admin", "download", "software", "discard", "secret") or (danger.kind == "power" and self._mode() == UNRESTRICTED)
        return Verdict("ask", danger.text, _shortened(command), danger.yes, always=always, about=danger.kind)

    # -- remembering ------------------------------------------------------------------------------

    def _note(self, tool: str, a: dict[str, Any]) -> None:
        """Keep track of what is being typed, so a command split over several steps is seen whole."""
        with self._lock:
            if tool == "set_clipboard":
                self._clipboard = str(a.get("text") or "")
            elif tool == "trigger_omarchy_action":
                self._typed.pop("menu", None)
                self._system_menu_at = self._clock() if str(a.get("action") or "").lower() == "system" else float("-inf")
            elif tool in _TYPING:
                text, place = str(a.get("text") or ""), self._place(tool, a)
                typed = ("" if tool == "clear_and_type" else self._typed.get(place, "")) + text
                self._typed[place] = "" if a.get("submit") else typed.rsplit("\n", 1)[-1][-4000:]
            elif tool == "press_key":
                self._note_key(str(a.get("key") or ""), self._place(tool, a))

    def _place(self, tool: str, a: dict[str, Any]) -> str:
        """Where typing goes: "terminal", "menu" (a launcher), or "" for any other window."""
        if tool == "type_in_terminal" or self._is_terminal(self._window(a.get("window_ref"))):
            return "terminal"
        return "menu" if self._desktop.hyprland.open_menu() else ""

    def _note_key(self, key: str, place: str) -> None:
        name = key.strip().lower().replace(" ", "")
        if IS_MAC:
            name = _as_ctrl(name)
        if name.startswith("super+") or name == "xf86poweroff":  # opens something of Omarchy's
            self._typed.pop("menu", None)
            self._system_menu_at = self._clock() if name in ("super+escape", "xf86poweroff") else float("-inf")
            return
        typed = self._typed.get(place, "")
        if name.rsplit("+", 1)[-1] in _RETURN or name in _EMPTIES:
            typed = ""
            if place == "menu":
                self._system_menu_at = float("-inf")
        elif name in _HISTORY and place == "terminal":
            typed = _EARLIER
        elif name in _PASTE:
            typed += self._clipboard_now()
        elif name == "backspace":
            typed = typed[:-1]
        elif name in ("ctrl+w", "ctrl+backspace"):
            typed = re.sub(r"\S*\s*$", "", typed)
        elif name in ("space", "tab"):
            typed += " "
        elif len(key.strip()) == 1:
            typed += key.strip()
        if place:
            self._typed[place] = typed

    def _clipboard_now(self) -> str:
        try:
            ok, text, _note = self._desktop.input.get_clipboard()
            return text if ok else self._clipboard
        except Exception:  # noqa: BLE001 - what Doji put there itself is still known
            return self._clipboard

    # -- looking things up ---------------------------------------------------------------------------

    def _fixed(self) -> bool:
        run = self._gate.current()
        return run is not None and not run.can_look

    def _request(self) -> str:
        owner = self._gate.owner()
        return owner.request if owner is not None else ""

    def _names(self, text: str) -> bool:
        """The user's own words contain this text (or this file's name)."""
        asked = _squeezed(self._request())
        return any(
            part and re.search(rf"(?<!\w){re.escape(part)}(?!\w)", asked)
            for part in {_squeezed(text), _squeezed(text.rstrip("/").rsplit("/", 1)[-1])}
        )

    def _asked_about(self, words: re.Pattern[str]) -> bool:
        return bool(words.search(self._request()))

    def _locked(self) -> bool:
        check = getattr(self._desktop.hyprland, "session_locked", None)
        return bool(check()) if callable(check) else False

    def _window(self, ref: Any) -> dict[str, Any] | None:
        try:
            return self._desktop.hyprland.resolve_window(str(ref or ""))
        except (LookupError, RuntimeError, OSError):
            return None

    def _window_for_click(self, a: dict[str, Any]) -> dict[str, Any] | None:
        if a.get("coordinate_space") == "screen" and a.get("x") is not None and a.get("y") is not None:
            return self._desktop.window_at(float(a["x"]), float(a["y"]))
        return self._window(a.get("window_ref"))

    def _is_terminal(self, window: dict[str, Any] | None) -> bool:
        from .desktop_service import is_terminal  # desktop_service imports the gate this module needs

        return window is not None and is_terminal(str(window.get("bundleID") or ""))

    def _element(self, tool: str, window: dict[str, Any] | None, a: dict[str, Any]) -> dict[str, str] | None:
        """{role, name} of what a click lands on, when the app tells."""
        atspi = getattr(self._desktop, "atspi", None)
        if window is None or atspi is None:
            return None
        if a.get("element_index") is not None:
            node = atspi.get_cached_node(window["windowID"], int(a["element_index"]))
            return {"role": str(node.dto.get("displayRole") or "").lower(), "name": str(node.dto.get("title") or "")} if node is not None else None
        if a.get("coordinate_space") == "screen" and a.get("x") is not None and a.get("y") is not None:
            return atspi.element_at(window, float(a["x"]), float(a["y"]))
        if a.get("x") is not None and a.get("y") is not None:
            point = self._desktop.screenshot_point_to_global(window["windowID"], window["frameAppKit"], float(a["x"]), float(a["y"]))
            return atspi.element_at(window, *point)
        return None

    def _password_wanted(self, window: dict[str, Any] | None, element_index: Any) -> bool:
        """The text would go into a password field."""
        if re.search(r"polkit|pinentry|askpass", self._desktop.hyprland.open_menu()):
            return True
        if window is None:
            return False
        app, title = str(window.get("bundleID") or ""), str(window.get("title") or "")
        if _PASSWORD_WINDOW.search(app) or _PASSWORD_TITLE.search(title):
            return True
        if self._is_terminal(window):
            return self._terminal(int(window.get("pid") or 0)).wants_password
        atspi = getattr(self._desktop, "atspi", None)
        if atspi is None:
            return False
        if element_index is not None:
            node = atspi.get_cached_node(window["windowID"], int(element_index))
            return node is not None and "password" in str(node.dto.get("displayRole") or "").lower()
        return "password" in str((atspi.focused_element(window) or {}).get("role") or "")
