"""Understands a typed or spoken yes, no, stop or go on, in English, in Filipino and mixed.

A yes can send a message or delete a file, so only plain ones count: "yes", "send it", "oo, ipadala
mo na". Anything that starts with a no is a no, whatever comes after it. The rest is neither.
"""

from __future__ import annotations

import re

# Say nothing about yes or no.
_FILLERS = frozenset({"please", "now", "then", "just", "thanks", "hey", "doji", "uh", "um", "po", "na", "nga", "lang", "muna", "paki"})
_YES = frozenset({
    "yes", "yep", "yeah", "yup", "y", "ok", "okay", "sure", "go", "go ahead", "go ahead and", "do it", "do that", "confirm", "proceed", "that's right",
    "oo", "opo", "oho", "sige", "ituloy", "ituloy mo", "tuloy mo", "gawin mo", "go mo",
})
_NO_STARTS = frozenset({
    "no", "nope", "nah", "n", "cancel", "stop", "never", "nevermind", "don't", "dont", "not", "wait",
    "hindi", "huwag", "hwag", "uwag", "wag", "kanselahin", "icancel", "ayoko", "ayaw", "teka", "mamaya", "itigil",
})
# "Top" is how a short "stop" is sometimes heard.
_STOP = frozenset({
    "stop", "top", "stop it", "stop that", "stop everything", "cancel", "cancel it", "cancel that", "never mind", "nevermind", "enough",
    "tigil", "itigil", "itigil mo", "itigil mo yan", "tumigil ka", "hinto", "ihinto mo", "huminto ka", "tama", "istop mo", "icancel mo",
})
_GO_ON = frozenset({"resume", "continue", "go on", "carry on", "keep going", "go ahead", "go", "tuloy", "tuloy mo", "ituloy", "ituloy mo", "magpatuloy ka", "sige"})
# For a guide that waits for the user: this step is done, or not needed.
_NEXT = frozenset({
    "next", "next one", "next step", "what's next", "done", "i'm done", "i did it", "did it", "got it", "ok", "okay", "skip", "skip it", "skip this",
    "tapos", "nagawa ko", "okay tapos", "ok tapos", "sunod", "susunod", "yung susunod", "ano susunod", "ano ang susunod",
})
# What people say for the button's own word. English needs only the word itself.
_FILIPINO = {
    "send": ("ipadala",), "post": ("ipost",), "reply": ("sagutin",), "delete": ("burahin", "tanggalin"), "erase": ("burahin",), "remove": ("tanggalin", "alisin"),
    "buy": ("bilhin",), "pay": ("bayaran",), "run": ("patakbuhin",), "close": ("isara",), "open": ("buksan",),
}


def _words(text: str) -> list[str]:
    plain = text.lower().replace("’", "'").replace("-", "")
    return re.findall(r"[a-zà-ÿ0-9']+", plain)


def _nearly(said: str, meant: str) -> bool:
    """One letter heard wrong: "itadala mo" for "ipadala mo"."""
    return len(said) == len(meant) >= 7 and sum(a != b for a, b in zip(said, meant)) <= 1


def _means_it(said: str, button: str, after_yes: bool = False) -> bool:
    """"send it" for a button that says Send. After a clear yes one letter may be wrong."""
    verb = " ".join(_words(button))
    if not verb or verb in ("yes", "no"):
        return False
    native = [*_FILIPINO.get(verb, ()), f"i{verb}", verb]
    ways = {verb, *(f"{verb} {what}" for what in ("it", "that", "them", "this")), *(f"{one} mo" for one in native), *native}
    return said in ways or (after_yes and any(_nearly(said, way) for way in ways))


def yes_or_no(text: str, button: str = "") -> bool | None:
    """True for a yes, False for a no, None for anything else. `button` is what the yes button says."""
    words = _words(text)
    if not words or len(words) > 9:
        return None
    meant = [word for word in words if word not in _FILLERS]
    if not meant:
        return None
    if meant[0] in _NO_STARTS:
        return False
    said = " ".join(meant)
    if said in _YES or _means_it(said, button):
        return True
    for count in (3, 2, 1):  # "yes, send it"
        if " ".join(meant[:count]) in _YES and len(meant) > count:
            rest = " ".join(meant[count:])
            return True if rest in _YES or _means_it(rest, button, after_yes=True) else None
    return None


def _bare(text: str) -> str:
    return " ".join(word for word in _words(text) if word not in _FILLERS)


def says_stop(text: str) -> bool:
    """True for "stop" and the like, when that is all there is."""
    return _bare(text) in _STOP


def says_go_on(text: str) -> bool:
    """True for "continue" and the like, for a paused run."""
    return _bare(text) in _GO_ON


def says_next(text: str) -> bool:
    """True for "next", "done" and the like, while a guide shows a step."""
    return _bare(text) in _NEXT | _GO_ON
