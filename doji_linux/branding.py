"""Branding, contract constants, and bundled resource paths for Doji on Linux."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "Doji"
TEMP_DIRECTORY_NAME = "doji"
DEFAULT_PORT = 4747
CONTRACT_VERSION = "2026-12-19"

IS_MAC = sys.platform == "darwin"
# Opens a file, a folder or an address with the app the user chose for it.
OPEN_COMMAND = "open" if IS_MAC else "xdg-open"

PRIMARY_ACCENT_HEX = "#408FF4"

REPO_ROOT = Path(__file__).resolve().parent.parent
LOGO_PATH = REPO_ROOT / "assets" / "doji.png"
SOUNDS_DIR = REPO_ROOT / "assets" / "sounds"


def _mac_temp() -> str:
    """The user's own temporary folder, which a session over SSH isn't told about."""
    try:
        return os.confstr(65537) or "/tmp"  # _CS_DARWIN_USER_TEMP_DIR
    except (OSError, ValueError):
        return "/tmp"


def temp_root() -> Path:
    base = os.environ.get("TMPDIR") or (_mac_temp() if IS_MAC else "/tmp")
    return Path(base) / TEMP_DIRECTORY_NAME


def runtime_manifest_path() -> Path:
    return temp_root() / "runtime-manifest.json"


def curl_auth_path() -> Path:
    """0600 curl config file (`header = "Authorization: Bearer ..."`) so scripts don't put the key on the command line."""
    return temp_root() / "curl-auth"


def api_token_path() -> Path:
    """0600 file holding the daemon's current local key."""
    return temp_root() / "api-token"


def write_private_file(path: Path, content: str) -> None:
    """Write a 0600 file atomically inside a 0700 directory so no other local user can read it."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent not in (Path("/tmp"), Path("/var/tmp")):
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def read_runtime_manifest(manifest: Path | None = None) -> dict[str, Any]:
    """Read runtime-manifest.json (baseURL, token, pid), or {} when missing or unreadable."""
    target = manifest or runtime_manifest_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def screenshots_dir() -> Path:
    return temp_root() / "screenshots"


# Doji was called Aspi: settings, skills and memory from that name move over on first use.
LEGACY_DIRECTORY_NAME = "aspi"


def _migrated(base: Path) -> Path:
    target = base / "doji"
    legacy = base / LEGACY_DIRECTORY_NAME
    if not target.exists() and legacy.is_dir():
        try:
            legacy.rename(target)
        except OSError:
            pass
    return target


def config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return _migrated(base)


def data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return _migrated(base)


def folders_allowed_path() -> Path:
    """Written by Doji's Mac app once the user let it look into Desktop, Documents and Downloads."""
    return data_dir() / "folders-allowed"


def tts_runtime_dir() -> Path:
    override = os.environ.get("DOJI_TTS_RUNTIME_DIR")
    if override:
        return Path(override).expanduser()
    return data_dir() / "tts"


def stt_runtime_dir() -> Path:
    """The speech-to-words model and its Python, put there by script/setup_speech.sh."""
    override = os.environ.get("DOJI_STT_RUNTIME_DIR")
    if override:
        return Path(override).expanduser()
    return data_dir() / "speech"


def script_command(name: str) -> str:
    """One of Doji's scripts the way the user can paste it into a terminal."""
    path = Path(__file__).resolve().parents[1] / "script" / name
    return f"~/{path.relative_to(Path.home())}" if path.is_relative_to(Path.home()) else str(path)


def settings_path() -> Path:
    return config_dir() / "settings.json"


# Shipped prompt markdown (defaults) and the per-user override directory.
BUNDLED_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def user_prompts_dir() -> Path:
    return config_dir() / "prompts"


def user_memory_path() -> Path:
    return config_dir() / "USER.md"


def learned_skills_path() -> Path:
    return config_dir() / "learned_skills.json"


def automations_path() -> Path:
    return config_dir() / "automations.json"
