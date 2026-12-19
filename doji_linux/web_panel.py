"""Doji's control panel in a browser, at / and /control. It shares its words, its list of settings and
its logic with the panel in the shell (qml/), so the two can't drift apart."""

from __future__ import annotations

import re
from pathlib import Path

from .branding import LOGO_PATH, REPO_ROOT

_WEB = Path(__file__).resolve().parent / "web"
_QML = REPO_ROOT / "qml"
_FILES = {
    "/": _WEB / "panel.html",
    "/control": _WEB / "panel.html",
    "/assets/panel.css": _WEB / "panel.css",
    "/assets/panel.js": _WEB / "panel.js",
    "/assets/shared.js": _QML / "panel.js",
    "/assets/words.json": _QML / "i18n" / "en.json",
    "/assets/settings.json": _QML / "settings.json",
    "/assets/doji_logo.png": LOGO_PATH,
}
_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
}
# Only Doji's own files run in the page, and no other page can put it in a frame to make the user click in it.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def page_file(path: str) -> tuple[bytes, str] | None:
    """What the browser gets for this address, and its type; None when it isn't one of the page's files."""
    file = _FILES.get(path)
    if file is None or not file.is_file():
        return None
    data = file.read_bytes()
    if path == "/assets/shared.js":
        data = _for_a_browser(data.decode("utf-8")).encode("utf-8")
    return data, _TYPES[file.suffix]


def _for_a_browser(library: str) -> str:
    """qml/panel.js without QML's own first line, as `Panel`, which is what the QML files call it too."""
    code = re.sub(r"^\.pragma library\n", "", library)
    names = re.findall(r"^(?:function|var) (\w+)", code, re.MULTILINE)
    return f"const Panel = (() => {{\n{code}\nreturn {{ {', '.join(names)} }}\n}})()\n"
