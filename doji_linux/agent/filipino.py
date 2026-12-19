"""Reads Filipino and mixed requests the way Doji's built-in commands are written, in English.

"Buksan mo ang Firefox at i-search ang weather" becomes "open Firefox and search for weather", so it is
as quick as the English sentence. Only the words that say what to do are changed; names, searches
and messages stay as they were said, and so does any sentence without Filipino in it. This is only
for finding the built-in command and the right engine: the agents get the user's own words.
"""

from __future__ import annotations

import re

# English verbs people put into Filipino: "i-search mo", "mag-play ka", "paki-open", "open mo".
_BORROWED = (
    "open", "close", "search", "google", "play", "pause", "stop", "mute", "unmute", "maximize", "fullscreen", "lock", "scroll", "click", "type",
    "send", "reply", "select", "copy", "paste", "delete", "save", "download", "upload", "install", "check", "summarize", "refresh", "reload", "undo",
    "next", "skip", "switch", "move", "resize", "focus", "highlight", "set", "rename", "create", "update", "run", "start", "launch", "show", "find",
    "read", "add", "remove", "share", "post", "message", "email", "translate", "edit", "fix", "compare", "sort", "press", "turn",
)
_VERBS = {
    "open": ("buksan", "magbukas"),
    "close": ("isara", "sarhan", "isarado"),
    "find": ("hanapin", "maghanap", "hanapan"),
    "play": ("patugtugin", "magpatugtog", "tugtugin", "panoorin"),
    "stop": ("itigil", "ihinto", "tumigil", "huminto"),
    "switch to": ("lumipat", "lipat"),
    "go to": ("pumunta", "punta", "puntahan"),
    "move": ("ilipat",),
    "volume up": ("lakasan",),
    "volume down": ("hinaan",),
    "click": ("pindutin",),
    "select": ("piliin",),
    "type": ("itype",),
    "delete": ("burahin",),
    "remove": ("tanggalin", "alisin"),
    "send": ("ipadala", "magpadala", "padalhan"),
    "reply to": ("sagutin", "sumagot"),
    "write": ("isulat", "sumulat", "magsulat"),
    "create": ("gumawa", "igawa", "gawan"),
    "read": ("basahin",),
    "summarize": ("ibuod", "buodin"),
    "show": ("ipakita",),
    "check": ("tingnan", "tignan", "suriin"),
    "copy": ("kopyahin",),
    "paste": ("idikit",),
    "rename": ("pangalanan",),
    "change": ("palitan", "baguhin"),
    "fix": ("ayusin",),
    "buy": ("bilhin", "bumili", "bilhan"),
    "remember": ("tandaan",),
    "turn off": ("patayin",),
    "turn on": ("buhayin",),
    "undo": ("ibalik",),
}
_NATIVE = {said: verb for verb, forms in _VERBS.items() for said in forms}
# "pakibuksan", "pakisara", "pakihanap": the polite form drops part of the verb.
_NATIVE |= {"paki" + said: verb for said, verb in _NATIVE.items()}
_NATIVE |= {
    "pakisara": "close", "pakihanap": "find", "pakitugtog": "play", "pakibasa": "read", "pakitigil": "stop", "pakihinto": "stop", "pakilipat": "move",
    "pakibura": "delete", "pakitanggal": "remove", "pakipadala": "send", "pakisagot": "reply to", "pakisulat": "write", "pakigawa": "create",
    "pakikita": "show", "pakipakita": "show", "pakitingnan": "check", "pakilakas": "volume up", "pakihina": "volume down", "pakiayos": "fix",
}

_START = re.compile(r"(?i)^(?:(?:hey|hi|hello|ok|okay|uy|hoy)[\s,]+)?(?:doji\b[\s,.:!]*)?(?:(?:pwede|puwede|pwedeng|puwedeng|maaari)\b(?:\s+(?:mo|ka|mong|kang|ba|bang|po|pong))*\s+|(?:gusto\s+kong|please)\s+)?")
_VERB = re.compile(
    r"(?i)^(?:(?P<native>" + "|".join(sorted(_NATIVE, key=len, reverse=True)) + r")"
    r"|(?:paki|mag|i)(?:-|(?=" + "|".join(_BORROWED) + r"))(?P<borrowed>[a-z]+)"
    r"|(?:i\s+)?(?P<plain>" + "|".join(_BORROWED) + r")(?=\s+(?:mo|ka|nga|niyo|ninyo)\b))(?![\w-])"
    r"(?!\s+(?:ako|tayo|kami|siya|sila|natin|namin|niya|nila)\b)"  # "bumili ako": telling, not asking
)
_SKIP = re.compile(r"(?i)^(?:\s*\b(?:mo|ka|nyo|niyo|ninyo|po|nga|na|lang|muna|ulit|uli|naman|sana|din|rin|pa|ko|ako|akin|sa\s+akin|para\s+sa\s+akin)\b)+")
_MARKER = re.compile(r"(?i)^\s*(?:(?:ang|yung|yong|iyong|'yung|’yung|ng|nang|si|kay|mga|lahat\s+ng)\s+)+")
# Where a new step starts: "at i-search ...", "tapos ihinto mo ...".
_NEXT = re.compile(r"(?i)[\s,]+(at|tapos|pagkatapos|saka|tsaka|then|and)\s+(?:then\s+)?")

_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "isa": 1, "dalawa": 2, "tatlo": 3, "apat": 4, "lima": 5, "anim": 6, "pito": 7, "walo": 8, "siyam": 9, "sampu": 10,
}
_PLACES = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "unang": 1, "ikalawang": 2, "pangalawang": 2, "pangatlong": 3, "ikatlong": 3, "pang-apat na": 4, "ikaapat na": 4, "panglimang": 5, "ikalimang": 5,
}
_SOUND = re.compile(r"(?i)^(?:the\s+)?(?:volume|tunog|sound|audio|speaker|speakers)?$")
_MUSIC = re.compile(r"(?i)^(?:the\s+|some\s+)?(?:music|musika|kanta|tugtog|tugtugin|song|playback|spotify)?$")
_SCREEN = re.compile(r"(?i)^(?:the\s+)?(?:screen|computer|pc|laptop)?$")
_DOWN = re.compile(r"(?i)\b(?:pababa|baba|ibaba|down)\b")
_UP = re.compile(r"(?i)\b(?:pataas|taas|itaas|up)\b")
_SITE = r"(youtube|google|github|reddit)"
_QUESTIONS = (
    (re.compile(r"(?i)^(?:ano|anong|anu-ano|ano-ano)\b.*\b(?:nasa|sa)\s+(?:aking\s+)?(?:i?s[ck]reen)\b.*$"), "what is on my screen"),
    (re.compile(r"(?i)^(?:ano|anong|anu-ano|ano-ano)\b.*\b(?:windows?|apps?)\b.*\b(?:bukas|nakabukas|open)\b.*$"), "what windows are open"),
)


def _numbers(text: str) -> str:
    """"workspace three", "workspace number 3", "the third workspace" and "workspace tatlo" -> "workspace 3"."""
    if "workspace" not in text.lower():
        return text
    text = re.sub(r"(?i)\b(?:the\s+)?(" + "|".join(_PLACES) + r")\s+workspace\b", lambda m: f"workspace {_PLACES[m.group(1).lower()]}", text)
    text = re.sub(r"(?i)\bworkspace\s+number\s+", "workspace ", text)
    text = re.sub(r"(?i)\b(?:twitch|which)\s+to\s+(?=workspace\b)", "switch to ", text)  # what a soft "switch" sounds like
    return re.sub(r"(?i)\bworkspace\s+(" + "|".join(_NUMBERS) + r")\b", lambda m: f"workspace {_NUMBERS[m.group(1).lower()]}", text)


def _pointing(text: str) -> str:
    """"window na ito" and "itong window" -> "this window"."""
    text = re.sub(r"(?i)\b(?:itong|'?’?tong|iyang|'?’?yang)\s+(\w+)", r"this \1", text)
    text = re.sub(r"(?i)\b(\w+)\s+na\s+(?:ito|'?’?to|iyan|'?’?yan)\b", r"this \1", text)
    return re.sub(r"(?i)^(?:ito|'?’?to|iyan|'?’?yan|iyon|'?’?yon|'?’?yun)(?=$|\s)", "this", text.strip())


def _step(said: str) -> str | None:
    """One step in English, or None when there is no Filipino command in it."""
    rest = _START.sub("", said, count=1)
    found = _VERB.match(rest)
    if found is None:
        return None
    verb = _NATIVE.get((found.group("native") or "").lower()) or str(found.group("borrowed") or found.group("plain")).lower()
    what = _SKIP.sub("", rest[found.end():]).strip(" ,")
    site = ""
    if place := re.match(rf"(?i)^sa\s+{_SITE}\s+(?:ng|ang|yung|si)\s+(.+)$", what) or re.match(rf"(?i)^(.+?)\s+sa\s+{_SITE}$", what):
        first, second = place.groups()
        site, what = (first, second) if re.fullmatch(f"(?i){_SITE}", first) else (second, first)
    if re.search(r"(?i)\s*\bsa\s+(?:(?:isang\s+)?bagong|new)\s+tab$", what):
        what = re.sub(r"(?i)\s*\bsa\s+(?:(?:isang\s+)?bagong|new)\s+tab$", " in a new tab", what)
    what = _pointing(_MARKER.sub("", what + " ").strip())

    if verb in ("volume up", "volume down"):
        level = re.search(r"(?i)\b(?:sa|hanggang|to)\s+(\d{1,3})\s*(?:%|percent|porsyento)?$", what)
        return f"volume to {level.group(1)}" if level else verb
    if verb == "set" and (level := re.match(r"(?i)^(?:volume|tunog|sound)\s+(?:sa|to)\s+(\d{1,3})\s*(?:%|percent|porsyento)?$", what)):
        return f"volume to {level.group(1)}"
    if verb in ("mute", "unmute") and _SOUND.match(what):
        return verb
    if verb in ("turn off", "turn on") and what and _SOUND.match(what):
        return "mute" if verb == "turn off" else "unmute"
    if verb in ("play", "pause", "stop") and not site and _MUSIC.match(what) and (what or verb != "stop"):
        return f"{verb} music"
    if verb in ("next", "skip") and _MUSIC.match(what):
        return "next song"
    if verb == "lock" and _SCREEN.match(what):
        return "lock screen"
    if verb == "scroll" and (way := "down" if _DOWN.search(what) else "up" if _UP.search(what) else ""):
        return f"scroll {way}"
    if verb in ("switch", "switch to", "go to"):
        return f"{'go to' if verb == 'go to' else 'switch to'} {re.sub(r'(?i)^(?:sa|to)\s+', '', what)}".strip()
    if verb == "move":
        return "move " + re.sub(r"(?i)\s+sa\s+(workspace\s+\S+)$", r" to \1", what)
    if verb in ("search", "google") or (verb == "find" and site):
        return f"search {site} for {what}" if site.lower() not in ("", "google") else f"search for {what}"
    return " ".join(f"{verb} {what}{f' on {site}' if site else ''}".split())


def in_english(text: str) -> str:
    """The request with its commands in English; unchanged when there is no Filipino command in it."""
    said = " ".join((text or "").split())
    plain = said.rstrip(" .!?")
    for question, meaning in _QUESTIONS:
        if question.match(_START.sub("", plain, count=1)):
            return meaning
    pieces = _NEXT.split(plain)  # step, word between, step, ...
    steps, filipino = [pieces[0]], False
    for between, piece in zip(pieces[1::2], pieces[2::2]):
        # "at" and "and" also stand inside names and searches: only a new command starts a new step.
        if _step(piece) is None and between.lower() in ("at", "and", "then"):
            steps[-1] += f" {between} {piece}"
        else:
            steps.append(piece)
    for index, step in enumerate(steps):
        if (english := _step(step)) is not None:
            steps[index], filipino = english, True
    return _numbers(" and ".join(steps)) if filipino else _numbers(said)
