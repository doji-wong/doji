"""Linux / Hyprland / Wayland capability and permission checks for Doji."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..branding import IS_MAC
from ..config import ADD_AGENT, detect_coding_agents


def check_hyprland() -> tuple[bool, str]:
    if not shutil.which("hyprctl"):
        return False, "hyprctl is not installed or not on PATH."
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False, "HYPRLAND_INSTANCE_SIGNATURE is not set (run inside a Hyprland session)."
    try:
        res = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0:
            return True, "Hyprland IPC is reachable."
        return False, f"hyprctl exited with {res.returncode}: {res.stderr.strip()}"
    except Exception as exc:
        return False, f"hyprctl check failed: {exc}"


def _check_ydotool() -> tuple[bool, bool, str]:
    """Return (installed, daemon_ready, detail). ydotool is only needed when the compositor has no virtual pointer."""
    if not shutil.which("ydotool"):
        return False, False, "ydotool isn't installed (only a fallback)."
    # Check common ydotoold socket locations
    uid = os.getuid()
    candidates = [
        os.environ.get("YDOTOOL_SOCKET"),
        f"/run/user/{uid}/.ydotool_socket",
        "/tmp/.ydotool_socket",
    ]
    for sock in candidates:
        if sock and Path(sock).exists():
            return True, True, f"ydotool socket ready at {sock}."
    # Check if ydotoold is running
    try:
        pg = subprocess.run(["pgrep", "-x", "ydotoold"], capture_output=True, timeout=1.0, check=False)
        if pg.returncode == 0:
            return True, True, "ydotoold process is running."
    except Exception:
        pass
    return True, False, "ydotool is installed, but ydotoold is not running."


def check_atspi() -> tuple[bool, str]:
    try:
        res = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.a11y.Bus",
                "--object-path",
                "/org/a11y/bus",
                "--method",
                "org.freedesktop.DBus.Properties.Get",
                "org.a11y.Status",
                "IsEnabled",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if res.returncode == 0 and "true" in res.stdout.lower():
            return True, "AT-SPI2 accessibility bus is enabled."
        if res.returncode == 0:
            return False, "AT-SPI2 is installed, but org.a11y.Status.IsEnabled is false."
        return False, res.stderr.strip() or "Could not query org.a11y.Bus."
    except Exception as exc:
        return False, f"AT-SPI2 probe failed: {exc}"


def _on_a_mac(base_url: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Files and the shell always work; the screen only through Doji's Mac app, when the user allowed it."""
    from ..mac.app_line import AppError, line

    try:
        allowed = line().ask("allowed", timeout=2.0)
    except AppError:
        allowed = {}
    control, pictures = bool(allowed.get("control")), bool(allowed.get("pictures"))
    agents = detect_coding_agents()
    here = [a["id"] for a in agents if a["available"]]
    permissions = {
        "accessibility": {"granted": control, "promptable": False}, "screenRecording": {"granted": pictures, "promptable": False},
        "checkedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "checkMs": 0.0, "platform": "macos",
        "capabilities": {"codingAgents": agents},
    }
    return permissions, {
        "ready": bool(here),
        "summary": "Doji runs on this Mac and can use the screen." if control and pictures else "Doji runs on this Mac. The user hasn't allowed it to use the screen yet.",
        "agent": ["Use POST /v1/agent/run." if control and pictures else "Use POST /v1/agent/run for work with files. The screen needs the user's permission first.",
                  *([f"Web control is available at {base_url}/control."] if base_url else [])],
        "user": [] if here else [f"For requests beyond the built-in commands, install an agent: {ADD_AGENT}"],
    }


def probe_permissions(base_url: str | None = None, input_backend: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (permissions_dto, bootstrap_instructions_dto) matching Doji's contract.

    input_backend is the daemon's LinuxInputBackend: it knows whether the compositor's own virtual
    keyboard and pointer work. Without it only the wtype and ydotool fallbacks are checked.
    """
    if IS_MAC:
        return _on_a_mac(base_url)
    started = time.perf_counter()

    hypr_ok, hypr_note = check_hyprland()
    grim_ok = shutil.which("grim") is not None
    wtype_ok = shutil.which("wtype") is not None
    wl_copy_ok = shutil.which("wl-copy") is not None
    ydotool_installed, ydotool_ready, ydotool_note = _check_ydotool()
    keyboard_ok = wtype_ok if input_backend is None else input_backend.keyboard_available()
    pointer_ok = ydotool_ready if input_backend is None else input_backend.pointer_available()
    atspi_enabled, atspi_note = check_atspi()
    uinput_exists = Path("/dev/uinput").exists()
    agents = detect_coding_agents()
    available_agents = [a["id"] for a in agents if a["available"]]

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    # Map Linux capabilities into Doji's core permission fields + rich Linux breakdown
    # accessibility = desktop inspection/control readiness (Hyprland + keyboard; AT-SPI enriches semantic nodes)
    accessibility_granted = hypr_ok and keyboard_ok
    screen_recording_granted = hypr_ok and grim_ok

    permissions_dto: dict[str, Any] = {
        "accessibility": {
            "granted": accessibility_granted,
            "promptable": False,
        },
        "screenRecording": {
            "granted": screen_recording_granted,
            "promptable": False,
        },
        "checkedAt": checked_at,
        "checkMs": elapsed_ms,
        "platform": "arch-linux-hyprland",
        "capabilities": {
            "hyprland": {"ok": hypr_ok, "detail": hypr_note},
            "grim": {"ok": grim_ok, "detail": "grim available" if grim_ok else "Install grim for screenshots."},
            "keyboard": {"ok": keyboard_ok, "detail": "Doji can type." if keyboard_ok else "Doji has no way to type."},
            "pointer": {"ok": pointer_ok, "detail": "Doji can click and scroll." if pointer_ok else "Doji has no way to click."},
            "wtype": {"ok": wtype_ok, "detail": "wtype is here as a fallback for typing." if wtype_ok else "wtype isn't installed (only a fallback)."},
            "wlCopy": {"ok": wl_copy_ok, "detail": "wl-copy available" if wl_copy_ok else "Install wl-clipboard."},
            "ydotool": {
                "installed": ydotool_installed,
                "ok": ydotool_ready,
                "uinput": uinput_exists,
                "detail": ydotool_note,
            },
            "atspi": {"ok": atspi_enabled, "detail": atspi_note},
            "codingAgents": agents,
        },
    }

    user_steps: list[str] = []
    agent_steps: list[str] = []

    if not hypr_ok:
        user_steps.append("Start Doji inside an active Hyprland Wayland session.")
    if not grim_ok:
        user_steps.append("Install screenshot capture: omarchy pkg add grim")
    if not keyboard_ok:
        user_steps.append("So Doji can type: omarchy pkg add wtype")
    if not pointer_ok:
        if not ydotool_installed:
            user_steps.append("So Doji can click and scroll: ./script/setup_linux.sh --install-optional (installs ydotool)")
        else:
            user_steps.append("So Doji can click and scroll: systemctl --user enable --now ydotool")
    if not atspi_enabled:
        user_steps.append(
            "Optional for semantic UI element trees: gsettings set org.gnome.desktop.interface toolkit-accessibility true"
        )
    if not available_agents:
        user_steps.append(f"For requests beyond the built-in commands, install an agent: {ADD_AGENT}")

    ready = hypr_ok and grim_ok and keyboard_ok
    if ready:
        extras = []
        if not pointer_ok:
            extras.append("clicking needs ydotool")
        if not atspi_enabled:
            extras.append("AT-SPI2 semantic tree disabled (vision + Hyprland active)")
        suffix = f" ({'; '.join(extras)})" if extras else ""
        summary = f"Doji Linux runtime is ready on Hyprland{suffix}."
        agent_steps.append("Call GET /v1/routes, POST /v1/list_apps, or POST /v1/agent/run to operate this machine.")
        if available_agents:
            agent_steps.append(f"Detected coding agents: {', '.join(available_agents)}.")
        if base_url:
            agent_steps.append(f"Web control fallback is available at {base_url}/control.")
    else:
        summary = "Doji Linux runtime is missing required Hyprland/Wayland tools."
        agent_steps.append("Pause desktop action calls until the user resolves the missing Linux dependencies.")

    instructions_dto = {
        "ready": ready,
        "summary": summary,
        "agent": agent_steps,
        "user": user_steps,
    }
    return permissions_dto, instructions_dto
