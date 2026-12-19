"""What Doji needs on this computer, whether it is there, and the exact command that fixes it when it isn't.

Shown in the settings, printed by script/check_setup.sh, and at the end of script/setup_linux.sh.
"""

from __future__ import annotations

import getpass
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from .branding import CONTRACT_VERSION, IS_MAC, runtime_manifest_path, script_command
from .config import ADD_AGENT, AGENT_NAMES, AGENT_SIGN_IN, DojiSettings, agent_signed_in, detect_coding_agents
from .linux.permissions import check_atspi, check_hyprland

# What a hotkey does, the name setup_linux.sh and setup_speech.sh give it, and what its command contains.
HOTKEYS = {
    "ask": ("Ask Doji", "doji toggleMini"),
    "about": ("Ask Doji about this", "doji askAboutScreen"),
    "stop": ("Stop Doji", "doji/script/stop.sh"),
    "talk": ("Talk to Doji", "talk.sh press"),
}
# The Mac app sets these itself (mac/Sources/App.swift).
MAC_KEYS = {"ask": "Control + Option + A", "about": "Control + Option + D", "talk": "Control + Option + S", "stop": "Control + Option + Escape"}
ADD_PILLOW = "python3 -m pip install pillow" if IS_MAC else "omarchy pkg add python-pillow"
ADD_CODEX = "brew install --cask codex" if IS_MAC else "omarchy install ai cli codex"
_MODIFIERS = ((64, "Super"), (4, "Ctrl"), (8, "Alt"), (1, "Shift"))


@dataclass(frozen=True)
class Check:
    id: str
    name: str
    ok: bool
    detail: str  # what is true now, in a sentence
    fix: str = ""  # a command to paste into a terminal
    then: str = ""  # what comes after the command
    needed: bool = True  # False: Doji works without it, only not as well


def report(checks: Iterable[Check]) -> dict[str, Any]:
    checks = list(checks)
    missing = sum(not c.ok and c.needed for c in checks)
    better = sum(not c.ok and not c.needed for c in checks)
    if not missing and not better:
        summary = "Doji has everything it needs."
    else:
        summary = "Doji works." if not missing else "Doji needs one more thing." if missing == 1 else f"Doji needs {missing} more things."
        if better:
            summary += " One thing could be better." if better == 1 else f" {better} things could be better."
    return {"contractVersion": CONTRACT_VERSION, "ok": True, "ready": not missing, "summary": summary, "checks": [asdict(c) for c in checks]}


def as_text(found: dict[str, Any]) -> str:
    """The report for a terminal."""
    lines = ["Doji's setup"]
    for check in found["checks"]:
        lines.append(f"  {'✓' if check['ok'] else '✗' if check['needed'] else '–'} {check['name']}: {check['detail']}")
        if check["fix"] and not check["ok"]:
            lines.append(f"      {check['fix']}")
            if check["then"]:
                lines.append(f"      {check['then']}")
    return "\n".join([*lines, "", found["summary"]])


# -- the checks -----------------------------------------------------------------------


def check_desktop(input_backend: Any, noticed: set[str]) -> list[Check]:
    """`noticed` is what Doji sees of the user's own input: "mouse", "keyboard"."""
    hyprland = check_hyprland()[0]
    names = check_atspi()[0]
    keyboard = "keyboard" in noticed
    return [
        Check("hyprland", "Windows", hyprland, "Doji can see and move your windows." if hyprland else "Doji can't reach Hyprland.",
              "omarchy-restart-shell", "Run it inside Hyprland, not over SSH."),
        _program("grim", "Pictures of the screen", "Doji can look at the screen.", "Doji can't look at the screen.", "grim"),
        Check("typing", "Typing", *_either(input_backend.keyboard_available(), "Doji can type.", "Doji has no way to type."), "omarchy pkg add wtype"),
        Check("clicking", "Mouse", *_either(input_backend.pointer_available(), "Doji can click and scroll.", "Doji has no way to click."),
              f"{script_command('setup_linux.sh')} --install-optional"),
        _program("wl-copy", "Clipboard", "Doji can copy and paste.", "Doji can't copy and paste.", "wl-clipboard"),
        Check("names", "Names of buttons", names, "Apps tell Doji what their buttons are called." if names else "Doji has to find buttons by their looks alone.",
              "gsettings set org.gnome.desktop.interface toolkit-accessibility true", "Apps that are open need a restart.", needed=False),
        Check("takeover", "Taking over", keyboard,
              "Doji pauses when you use the mouse or the keyboard." if keyboard else "Doji pauses when you move the mouse, but not when you type.",
              f"sudo usermod -aG input {shlex.quote(getpass.getuser())}", "Then log out and in again. Other programs of yours can read the keyboard after that, too.", needed=False),
    ]


def check_mac(allowed: dict[str, Any]) -> list[Check]:
    """`allowed`: what macOS lets Doji's app do, or `why` nobody can say (mac/app_line.py). Files work without it."""
    how = "Click the dog in the menu bar with the right button and choose Allow the screen."
    why = str(allowed.get("why") or "")
    return [
        Check("files", "Files", True, "Doji can work with your files and put them back."),
        Check("windows", "Mouse and keyboard", *_either(bool(allowed.get("control")), "Doji can use windows, the mouse and the keyboard.",
                                                        why or f"Doji may not use windows, the mouse and the keyboard yet. {how}"), needed=False),
        Check("pictures", "Pictures", *_either(bool(allowed.get("pictures")), "Doji can see the screen.", why or f"Doji may not see the screen yet. {how}"), needed=False),
        _hotkeys(MAC_KEYS),
    ]


def _either(ok: bool, yes: str, no: str) -> tuple[bool, str]:
    return ok, yes if ok else no


def _program(program: str, name: str, yes: str, no: str, package: str) -> Check:
    return Check(program, name, *_either(shutil.which(program) is not None, yes, no), f"omarchy pkg add {package}")


def check_agents(settings: DojiSettings) -> list[Check]:
    if settings.backend == "api":
        ok = bool(settings.apiBaseURL and settings.apiModel)
        return [Check("agent", "Model", ok, f"Requests go to {settings.apiModel}." if ok else "Doji doesn't know which model to use. Choose one in the settings.")]
    installed = [a["id"] for a in detect_coding_agents() if a["available"]]
    if settings.backend == "instant":
        return [Check("agent", "Agent", True, "Doji uses only its built-in commands, as you chose.")]
    if not installed:
        return [Check("agent", "Agent", False, "Without an agent Doji only knows its built-in commands.", ADD_AGENT,
                      "Or codex, agy or opencode instead of claude. Then start it once to sign in.")]
    agent = settings.codingAgent if settings.codingAgent in installed else installed[0]
    name, checks = AGENT_NAMES[agent], []
    chosen = [agent, settings.quickAgent, settings.screenAgent if settings.screenEngine == "agent" else ""]
    for one in dict.fromkeys(a for a in chosen if a in installed):
        its, signed_in = AGENT_NAMES[one], agent_signed_in(one)
        detail = {True: f"{its} is signed in.", False: f"{its} isn't signed in.", None: f"{its} is installed. Doji can't see whether it is signed in."}
        checks.append(Check("agent" if one == agent else f"agent-{one}", "Agent", signed_in is not False, detail[signed_in], AGENT_SIGN_IN[one]))
    if settings.screenEngine == "fast" and "codex" not in chosen:
        here = "codex" in installed
        fast = here and agent_signed_in("codex") is True
        checks.append(Check("engine", "Fast engine", fast,
                            "Work on the screen goes through Codex, on your ChatGPT plan." if fast else f"Without Codex, {name} does the work on the screen, which is slower.",
                            AGENT_SIGN_IN["codex"] if here else f"{ADD_CODEX} && codex login", needed=False))
    return checks


def check_hotkeys(binds: list[dict[str, Any]], config: str) -> Check:
    keys = hotkeys(binds)
    here = {what for what, (_, command) in HOTKEYS.items() if what in keys or command in config}
    absent = [words for what, words in (("ask", "ask Doji"), ("stop", "stop Doji")) if what not in here]
    if absent:
        return Check("hotkeys", "Hotkeys", False, f"There is no hotkey to {' or '.join(absent)}.", script_command("setup_linux.sh"))
    return _hotkeys(keys)


def _hotkeys(keys: dict[str, str]) -> Check:
    does = {"ask": "asks", "about": "asks about what's on the screen", "stop": "stops Doji"}
    said = [f"{keys[what]} {words}" for what, words in does.items() if what in keys]
    return Check("hotkeys", "Hotkeys", True, (", ".join(said) if said else "Your own keys are set") + ".")


def hotkeys(binds: list[dict[str, Any]]) -> dict[str, str]:
    """The keys in use: {"ask": "Super + Shift + A"}."""
    found: dict[str, str] = {}
    for bind in binds:
        for what, (name, _) in HOTKEYS.items():
            if bind.get("description") == name and what not in found:
                mask, key = int(bind.get("modmask") or 0), str(bind.get("key") or "")
                found[what] = " + ".join([*(word for bit, word in _MODIFIERS if mask & bit), key.upper() if len(key) == 1 else key.capitalize()])
    return found


def hyprland_binds() -> list[dict[str, Any]]:
    try:
        said = subprocess.run(["hyprctl", "binds", "-j"], capture_output=True, text=True, timeout=2.0, check=False)
        found = json.loads(said.stdout)
        return found if isinstance(found, list) else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def hyprland_config() -> str:
    """The user's own Hyprland files, for hotkeys that have another name."""
    folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hypr"
    text = []
    for path in sorted([*folder.glob("*.lua"), *folder.glob("*.conf")]):
        try:
            text += [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if not line.lstrip().startswith(("--", "#"))]
        except OSError:
            continue
    return "\n".join(text)


def check_voice(settings: DojiSettings, listening: dict[str, Any], speaking: dict[str, Any], keys: dict[str, str], closed: bool = False) -> list[Check]:
    """`closed`: macOS doesn't let Doji use the microphone yet."""
    ready, fix = bool(listening.get("ready")), str(listening.get("fix") or "")
    if ready:
        how = f"Hold {keys['talk']} and talk." if "talk" in keys else "Click the microphone and talk."
        if closed:
            how = f"Doji may not use the microphone yet. {how[:-1]}: macOS asks you then."
    else:  # without a command that fixes it, the hint says what to do
        how = "You can't talk to Doji yet." if fix else str(listening.get("setupHint") or "")
    checks = [Check("talking", "Talking", ready and not closed, how, fix, needed=False)]
    if settings.voiceMode != "off":
        ok = bool(speaking.get("ready"))
        checks.append(Check("voice", "Reading aloud", ok, "Doji can read answers aloud." if ok else "Doji has no voice yet.", script_command("setup_tts.sh"), needed=False))
    return checks


def check_running(root: Path, daemon_started: float, shell_started: float | None) -> Check:
    """Doji is on the screen, and nothing older than the files on disk is still running."""
    if shell_started is None:
        return Check("running", "Omarchy's shell", False, "The shell doesn't show Doji.", "omarchy-restart-shell")
    if newest(root / "qml", ".qml", ".js", ".json") > shell_started:
        return Check("running", "Omarchy's shell", False, "The shell still shows an older Doji.", "omarchy-restart-shell", needed=False)
    if newest(root / "doji_linux", ".py") > daemon_started:
        return _old_daemon()
    return Check("running", "Omarchy's shell", True, "Doji is on the screen.")


def check_running_mac(root: Path, daemon_started: float) -> Check:
    return _old_daemon() if newest(root / "doji_linux", ".py") > daemon_started else Check("running", "Doji", True, "Doji is running.")


def _old_daemon() -> Check:
    return Check("running", "Doji", False, "An older Doji is still running.", script_command("start.sh"), needed=False)


def newest(folder: Path, *kinds: str) -> float:
    """When the last file of these kinds changed. They are the ones that are read only at the start."""
    return max((p.stat().st_mtime for p in folder.rglob("*") if p.suffix in kinds), default=0.0)


# -- in a terminal --------------------------------------------------------------------


def from_terminal(wait: float = 0.0) -> int:
    """Print what is there and what isn't; 0 when Doji has what it needs. `wait`: seconds Doji may take to show up."""
    missing, found, end = check_pillow(), None, time.monotonic() + wait
    while missing is None:
        found = _ask_daemon()
        if time.monotonic() >= end or (found and not any(c["id"] == "running" and c["needed"] and not c["ok"] for c in found["checks"])):
            break
        time.sleep(0.5)
    found = found or report([missing or Check("running", "Doji", False, "Doji isn't running.", script_command("start.sh"))])
    print(as_text(found))
    return 0 if found["ready"] else 1


def check_pillow() -> Check | None:
    """Nothing runs without it, and Omarchy doesn't have it from the start. None when it is there."""
    if importlib.util.find_spec("PIL"):
        return None
    return Check("pillow", "Pictures", False, "Doji can't start, because Python can't open pictures yet.", ADD_PILLOW)


def _ask_daemon() -> dict[str, Any] | None:
    try:
        manifest = json.loads(runtime_manifest_path().read_text(encoding="utf-8"))
        address = manifest["baseURL"]
        headers = {"Authorization": f"Bearer {manifest['token']}"} if manifest.get("token") else {}
        req = urllib.request.Request(f"{address}/v1/setup", headers=headers)
        with urllib.request.urlopen(req, timeout=30.0) as reply:
            return json.load(reply)
    except urllib.error.HTTPError:  # a Doji from before this check
        return report([_old_daemon()])
    except (OSError, ValueError, KeyError):
        return None
