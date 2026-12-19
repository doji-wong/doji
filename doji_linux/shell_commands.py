"""What a shell command would do, read from its text.

guard.py asks about text Doji is about to run in a terminal, and guard_hook.py about the commands
Claude Code runs itself. Recognised are commands that wipe a disk or a home folder, delete for
good, need administrator rights, switch the computer off, throw changes away, show secrets, or
send something to other people.

Only the text is read: what a script, an alias or a variable hides is not seen.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
from dataclasses import dataclass
from typing import Iterator


@dataclass(frozen=True)
class Danger:
    """Why a command must not run, or not without a yes."""

    kind: str
    # kind "never": what it would do ("erase a disk"). Every other kind: the question for the user.
    text: str
    yes: str = "Run"


# The first kind found here decides when a command does several things.
_ORDER = ("never", "doji", "power", "admin", "delete", "secret", "download", "software", "discard", "send")

_SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh"}
_ADMIN = {"sudo", "doas", "pkexec", "run0", "su"}
# Programs that run the command behind them.
_WRAPPERS = _ADMIN | {
    "env", "command", "builtin", "nohup", "time", "nice", "ionice", "exec", "setsid", "stdbuf", "timeout", "xargs", "watch",
    "systemd-run", "uwsm-app", "then", "do", "else", "elif", "if", "while", "until", "!", "{", "}", "busybox", "strace",
}

_DISK = re.compile(r"^/dev/(?:sd[a-z]|hd[a-z]|vd[a-z]|nvme\d|mmcblk\d|disk/|mapper/|dm-\d|md\d|loop\d)")
_DISK_TOOLS = {"wipefs", "blkdiscard", "mke2fs", "mkswap", "sgdisk", "sfdisk", "fdisk", "cfdisk", "gdisk", "parted"}
_ONLY_LISTS = {"-l", "--list", "-d", "--dump", "-p", "--print", "print", "-J", "-V", "--version", "--help"}
_FORK_BOMB = re.compile(r"(\S+)\s*\(\s*\)\s*\{[^}]*\1\s*\|\s*\1[^}]*\}")

# Folders anyone can fill again, and places meant for passing files.
_REBUILT = {
    "node_modules", "dist", "build", "target", "__pycache__", ".venv", "venv", ".next", ".nuxt", ".cache", "coverage",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".turbo", ".parcel-cache", "out",
}

_DOWNLOAD_AND_RUN = re.compile(
    r"\b(?:curl|wget)\b[^\n;]*\|\s*(?:\w+\s+)*?(?:sudo\s+(?:-\S+\s+)*)?(?:ba|z|fi|da|k)?sh\b"
    r"|\b(?:curl|wget)\b[^\n;]*\|\s*(?:sudo\s+)?(?:python3?|perl|ruby|node)\b"
    r"|\b(?:(?:ba|z|fi|da|k)?sh|source|eval|\.)\s+(?:-\w+\s+)*[\"']?(?:<\(|\$\(|`)\s*(?:curl|wget)\b"
)
# Doji's own answers and settings belong to the user.
_DOJI_API = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]):\d+/v1/(?:agent/(?:answer|plans/run|run|ask|settings|resume|next|hold)|companion)\b")

# Programs that show a file or copy it somewhere.
_READERS = {
    "cat", "bat", "less", "more", "most", "head", "tail", "tac", "nl", "grep", "egrep", "fgrep", "rg", "ag", "ack", "sed", "awk", "gawk",
    "cut", "sort", "uniq", "strings", "xxd", "od", "hexdump", "base64", "base32", "cp", "mv", "scp", "rsync", "curl", "wget", "nc", "ncat",
    "socat", "tar", "zip", "7z", "gzip", "vim", "vi", "nvim", "nano", "micro", "emacs", "helix", "hx", "code", "cursor", "zed", "subl",
    "xdg-open", "open", "gio", "wl-copy", "xclip", "xsel", "tee", "source", ".", "diff", "jq", "yq", "python", "python3", "node", "perl",
    "ruby", "sqlite3", "dd", "install", "ln", "printenv",
}

_HOME_SECRETS = (
    ".gnupg", ".local/share/keyrings", ".password-store", ".pki", ".mozilla", ".zen", ".librewolf", ".config/chromium",
    ".config/google-chrome", ".config/microsoft-edge", ".config/BraveSoftware", ".config/vivaldi", ".config/opera",
    ".config/Bitwarden", ".config/1Password", ".config/keepassxc", ".config/gcloud", ".aws/credentials", ".netrc",
    ".git-credentials", ".config/gh/hosts.yml", ".codex/auth.json", ".claude/.credentials.json", ".claude.json",
    ".docker/config.json", ".kube/config", ".npmrc", ".pypirc", ".gemini/oauth_creds.json", ".local/share/opencode/auth.json",
)
_SSH_NOT_SECRET = {"config", "known_hosts", "known_hosts.old", "authorized_keys"}
_ENV_NOT_SECRET = (".example", ".sample", ".template", ".defaults", ".dist")
_PRIVATE_KEY_NAME = re.compile(r"^id_(?:rsa|ed25519|ecdsa|dsa)(?:_sk)?$|\.(?:kdbx|p12|pfx)$|^(?:.*private.*|.*[-_.]key)\.pem$", re.IGNORECASE)


def _home() -> str:
    return os.path.expanduser("~")


def full_path(text: str, cwd: str | None = None) -> str | None:
    """An absolute path for a word of a command, or None when it can't be told from the text."""
    path = text.strip()
    if path.startswith("file://"):
        path = path[7:]
    for name in ("${HOME}", "$HOME"):
        if path.startswith(name):
            path = _home() + path[len(name):]
    path = os.path.expanduser(path)
    if "$" in path or "`" in path:
        return None
    if not path.startswith("/"):
        if cwd is None:
            return None
        path = os.path.join(cwd, path)
    # A pattern at the end stands for everything in its folder.
    path = re.sub(r"/(?:\*|\.\*|\{[^/]*\}|\.\[[^/]*)$", "/", path)
    return os.path.normpath(path)


def secret_path(text: str, cwd: str | None = None) -> bool:
    """True for files that hold passwords, keys or logins."""
    word = text.strip().strip("\"'")
    if not word or word.startswith("-"):
        return False
    path = full_path(word, cwd) or word
    name = os.path.basename(path.rstrip("/"))
    if name == ".env" or (name.startswith(".env.") and not name.endswith(_ENV_NOT_SECRET)):
        return True
    if _PRIVATE_KEY_NAME.search(name):
        return True
    if path in ("/etc/shadow", "/etc/gshadow"):
        return True
    home = _home()
    if path.startswith(home + "/.ssh"):
        return name not in _SSH_NOT_SECRET and not name.endswith(".pub")
    return any(path == f"{home}/{place}" or path.startswith(f"{home}/{place}/") for place in _HOME_SECRETS)


def _everything(path: str) -> str | None:
    """What is lost when this folder goes, for folders that hold a whole home or system."""
    home = _home()
    if path == "/":
        return "the whole system"
    if path == home or path == os.path.dirname(home):
        return "your whole home folder"
    parts = path.strip("/").split("/")
    if len(parts) == 1 and parts[0] != "tmp":
        return f"the system folder {path}"
    if len(parts) == 2 and parts[0] == "usr":
        return f"the system folder {path}"
    return None


def _passing(path: str) -> bool:
    """Temporary places, where deleting loses nothing."""
    places = ["/tmp", "/var/tmp", os.path.join(_home(), ".cache")]
    if os.environ.get("TMPDIR"):
        places.append(os.environ["TMPDIR"].rstrip("/"))
    return any(path.startswith(place + "/") for place in places)


# -- reading the text ----------------------------------------------------------------------


def _without_heredocs(text: str) -> str:
    """Drop the text between <<EOF and EOF: it is written to a file or a message, not run."""
    out: list[str] = []
    waiting: list[tuple[str, bool]] = []
    for line in text.split("\n"):
        if waiting:
            word, keep = waiting[0]
            if line.strip() == word:
                waiting.pop(0)
            elif keep:
                out.append(line)
            continue
        found = re.findall(r"<<-?\s*([\"']?)([A-Za-z_]\w*)\1", line)
        if found:
            first = os.path.basename((line.split() or [""])[0])
            waiting = [(word, first in _SHELLS or first in _ADMIN or first == "ssh") for _quote, word in found]
        out.append(line)
    return "\n".join(out)


def _tokens(text: str) -> list[str]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # a quote is still open
        return re.findall(r"[();<>|&\n]+|[^\s();<>|&]+", text.replace('"', " ").replace("'", " "))


@dataclass
class _Command:
    words: list[str]
    writes: list[str]  # files behind > and >>
    reads: list[str]  # files behind <


def _commands(text: str, depth: int = 0) -> Iterator[_Command]:
    """The single commands in a line, also inside quotes, $( ) and `bash -c`."""
    if depth > 4:
        return
    for inner in re.findall(r"`([^`]+)`", text):
        yield from _commands(inner, depth + 1)
    current = _Command([], [], [])
    into: list[str] | None = None
    for token in [*_tokens(text), "\n"]:
        if re.fullmatch(r"[();<>|&\n]+", token):
            if re.fullmatch(r"&?>{1,2}[|&]?|<{1,3}", token):
                into = current.writes if ">" in token else current.reads
                continue
            if current.words or current.writes:
                yield from _expand(current, depth)
            current, into = _Command([], [], []), None
        elif into is not None:
            into.append(token)
            into = None
        else:
            if "$(" in token:
                for inner in re.findall(r"\$\((.+)\)", token, re.DOTALL):
                    yield from _commands(inner, depth + 1)
            current.words.append(token)


def _expand(command: _Command, depth: int) -> Iterator[_Command]:
    """The command itself, and the one it starts (`sudo rm`, `bash -c "rm"`, `ssh host rm`)."""
    words = list(command.words)
    while words and re.match(r"^[A-Za-z_]\w*\+?=", words[0]):
        words.pop(0)
    if not words:
        if command.writes:
            yield command
        return
    program = os.path.basename(words[0])
    yield _Command([program, *words[1:]], command.writes, command.reads)
    rest = words[1:]
    if program in _WRAPPERS:
        if program == "su":
            for option, script in zip(rest, rest[1:]):
                if option in ("-c", "--command"):
                    yield from _commands(script, depth + 1)
            return
        # The command starts at the first word that isn't an option. After an option it may also be
        # that option's value ("sudo -u me rm"), so the next such word counts too.
        starts = [i for i, w in enumerate(rest) if not re.match(r"-|\w+=|\d+(?:\.\d+)?[smhd]?$|\{\}$", w)][:2]
        for i in starts[: 2 if starts and starts[0] > 0 and rest[starts[0] - 1].startswith("-") else 1]:
            yield from _expand(_Command(rest[i:], [], []), depth + 1)
    elif program in _SHELLS:
        for i, word in enumerate(rest):
            if re.fullmatch(r"-\w*c", word) and i + 1 < len(rest):
                yield from _commands(rest[i + 1], depth + 1)
                break
    elif program == "eval":
        yield from _commands(" ".join(rest), depth + 1)
    elif program == "ssh":
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-i", "-p", "-l", "-o", "-F", "-J", "-L", "-R", "-D", "-b", "-c") else rest[1:]
        if len(rest) > 1:
            yield from _commands(" ".join(rest[1:]), depth + 1)


# -- judging one command ----------------------------------------------------------------------


def _short_flags(args: list[str]) -> str:
    return "".join(a[1:] for a in args if re.fullmatch(r"-[A-Za-z]+", a))


def _delete(args: list[str], cwd: str | None) -> Danger | None:
    flags, targets = _short_flags(args), [a for a in args if not a.startswith("-")]
    recursive = "r" in flags or "R" in flags or "--recursive" in args
    if "--no-preserve-root" in args:
        return Danger("never", "delete the whole system")
    here = False
    harmless = bool(targets)
    for target in targets:
        path = full_path(target, cwd)
        if path is None:
            here = here or target in ("*", ".", "./", "./*", ".*", "..", "../", "../*", "**")
            harmless = harmless and os.path.basename(target.rstrip("/")) in _REBUILT
            continue
        if recursive and (lost := _everything(path)):
            return Danger("never", f"delete {lost}")
        pattern = "*" in target
        rebuilt = os.path.basename(path) in _REBUILT
        harmless = harmless and (rebuilt or (_passing(path) and not (pattern and path in ("/tmp", "/var/tmp"))))
    if harmless:
        return None
    if here:
        return Danger("delete", "Delete everything in the current folder for good?", "Delete")
    return Danger("delete", "Delete this for good?", "Delete")


def _power(program: str, args: list[str]) -> Danger | None:
    words = " ".join([program, *args]).lower()
    if program in ("poweroff", "halt") or re.search(r"\b(?:systemctl|loginctl|omarchy system|init)\b.*\b(?:poweroff|halt|shutdown|0)\b", words):
        return Danger("power", "Shut down the computer? Unsaved work will be lost.", "Shut down")
    if program == "shutdown":
        if {"-c", "--help", "--show"} & set(args):
            return None
        if {"-r", "--reboot"} & set(args):
            return Danger("power", "Restart the computer? Unsaved work will be lost.", "Restart")
        return Danger("power", "Shut down the computer? Unsaved work will be lost.", "Shut down")
    if program == "omarchy-system-shutdown":
        return Danger("power", "Shut down the computer? Unsaved work will be lost.", "Shut down")
    if program in ("reboot", "omarchy-system-reboot") or re.search(r"\b(?:systemctl|loginctl|omarchy system)\b.*\b(?:reboot|kexec|soft-reboot)\b", words):
        return Danger("power", "Restart the computer? Unsaved work will be lost.", "Restart")
    if program == "omarchy-system-logout" or re.search(
        r"\bomarchy system logout\b|\bloginctl (?:terminate|kill)-(?:user|session)\b|\bhyprctl\b.*\bexit\b|\buwsm stop\b", words
    ):
        return Danger("power", "Log out? Unsaved work will be lost.", "Log out")
    return None


def _git(args: list[str]) -> Danger | None:
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in ("-C", "-c", "--git-dir", "--work-tree") else args[1:]
    if not args:
        return None
    verb, rest = args[0], args[1:]
    flags = _short_flags(rest)
    if verb == "push":
        if any(a.startswith("--force") or a in ("--mirror", "--delete", "-d") for a in rest) or "f" in flags or any(a.startswith("+") for a in rest):
            return Danger("discard", "Overwrite or delete history on the server?", "Overwrite")
        return None
    lost = (
        (verb == "reset" and "--hard" in rest)
        or (verb == "clean" and ("f" in flags or "--force" in rest) and "n" not in flags and "--dry-run" not in rest)
        or (verb in ("checkout", "restore") and ("f" in flags or "--force" in rest or any(a in (".", "*", ":/", "./") for a in rest)) and "--staged" not in rest)
        or (verb == "stash" and rest[:1] in (["drop"], ["clear"]))
        or (verb == "branch" and "D" in flags)
    )
    if lost:
        return Danger("discard", "Throw away changes? They can't be brought back.", "Throw away")
    if verb == "send-email":
        return Danger("send", "Send this email?", "Send")
    return None


def _sends(program: str, args: list[str]) -> bool:
    if program in ("mail", "mailx", "sendmail", "msmtp", "swaks", "s-nail"):
        return True
    if program in ("mutt", "neomutt"):
        return "-s" in args
    if program == "gh":
        pair = [a for a in args if not a.startswith("-")][:2]
        return len(pair) == 2 and pair[0] in ("pr", "issue", "release", "gist", "discussion", "repo") and pair[1] in (
            "create", "comment", "merge", "close", "delete", "edit", "review", "archive", "transfer", "reopen")
    if program in ("npm", "pnpm", "yarn", "bun", "cargo", "poetry", "uv"):
        return "publish" in args[:2] and "--dry-run" not in args
    return program == "twine" and "upload" in args[:1]


def _judge(command: _Command, cwd: str | None) -> Iterator[Danger]:
    for target in command.writes:
        if _DISK.match(target):
            yield Danger("never", "overwrite a disk")
    if not command.words:
        return
    program, args = command.words[0], command.words[1:]
    flags = _short_flags(args)
    plain = [a for a in args if not a.startswith("-")]

    if program in ("rm", "srm"):
        if danger := _delete(args, cwd):
            yield danger
    elif program in ("shred", "unlink"):
        yield Danger("never", "erase a disk") if any(_DISK.match(a) for a in plain) else Danger("delete", "Delete this for good?", "Delete")
    elif program == "find" and ("-delete" in args or re.search(r"-(?:exec|execdir|ok)\s+(?:sudo\s+)?(?:/bin/)?rm\b", " ".join(args))):
        roots = [full_path(a, cwd) for a in args[: next((i for i, a in enumerate(args) if a.startswith("-")), len(args))]]
        whole = next((lost for r in roots if r and (lost := _everything(r))), None)
        narrowed = any(a in ("-name", "-iname", "-path", "-regex", "-mtime", "-size", "-newer", "-empty", "-mmin") for a in args)
        if whole and not narrowed:
            yield Danger("never", f"delete {whole}")
        elif not (roots and all(r and _passing(r) for r in roots)):
            yield Danger("delete", "Delete these files for good?", "Delete")
    elif program in ("trash-empty", "gtrash") or (program == "gio" and args[:1] == ["trash"] and "--empty" in args):
        yield Danger("delete", "Empty the trash for good?", "Empty")
    elif program.startswith("mkfs") or program in _DISK_TOOLS:
        if program == "wipefs" and not ("a" in flags or "o" in flags or "--all" in args or "--offset" in args):
            return
        if program.startswith("mkfs") or not set(args) & _ONLY_LISTS:
            yield Danger("never", "erase a disk")
    elif program == "dd":
        target = next((a[3:] for a in args if a.startswith("of=")), "")
        if _DISK.match(target):
            yield Danger("never", "overwrite a disk")
    elif program in ("tee", "cp", "mv", "cat", "install", "pv") and any(_DISK.match(a) for a in (plain[-1:] if program in ("cp", "mv", "install") else plain if program == "tee" else [])):
        yield Danger("never", "overwrite a disk")
    elif program in ("chmod", "chown", "chgrp") and ("R" in flags or "--recursive" in args):
        for target in plain[1:]:
            path = full_path(target, cwd)
            if path and (whole := _everything(path)):
                yield Danger("never", f"change who may use {whole}")
    elif program in ("mv",) and any((p := full_path(a, cwd)) and _everything(p) for a in plain[:-1]):
        yield Danger("never", "move away a whole home or system folder")
    elif program == "git":
        if danger := _git(list(args)):
            yield danger

    if program in _ADMIN:
        yield Danger("admin", "Run this as administrator?")
    if program in ("pacman", "yay", "paru") and any(re.match(r"^-R|^--remove", a) for a in args):
        yield Danger("software", "Remove this software?", "Remove")
    if program in ("omarchy-pkg-drop", "omarchy-pkg-remove") or program.startswith("omarchy-remove-") or (
        program in ("flatpak", "snap") and plain[:1] and plain[0] in ("uninstall", "remove")
    ):
        yield Danger("software", "Remove this software?", "Remove")
    if program in ("omarchy-reinstall", "omarchy-reinstall-configs", "omarchy-hibernation-remove"):
        yield Danger("discard", "Reset this part of Omarchy? Your changes to it will be lost.", "Reset")
    if program in ("crontab",) and "r" in flags:
        yield Danger("delete", "Delete all of your scheduled commands?", "Delete")
    if danger := _power(program, args):
        yield danger
    if _sends(program, args):
        yield Danger("send", "Send or publish this?", "Send")
    if program in _READERS and any(secret_path(a, cwd) for a in plain) or any(secret_path(r, cwd) for r in command.reads):
        yield Danger("secret", "Open a file that holds passwords or keys?", "Open")


def inspect(text: str, cwd: str | None = None) -> Danger | None:
    """The most serious thing a command line would do, or None when nothing stands out.

    `cwd` is the folder it runs in, when that is known.
    """
    if not text.strip():
        return None
    if _FORK_BOMB.search(text):
        return Danger("never", "freeze the computer")
    found: list[Danger] = []
    if _DOJI_API.search(text):
        found.append(Danger("doji", "answer for the user"))
    if _DOWNLOAD_AND_RUN.search(text):
        found.append(Danger("download", "Run a script from the internet?"))
    for command in _commands(_without_heredocs(text)):
        found.extend(_judge(command, cwd))
    return min(found, key=lambda d: _ORDER.index(d.kind), default=None)


# -- which files a command is about ----------------------------------------------------------------

# They only look, or have nothing to do with files.
_ONLY_LOOK = {
    "ls", "eza", "tree", "cat", "bat", "less", "more", "head", "tail", "tac", "nl", "grep", "egrep", "fgrep", "rg", "ag", "wc", "stat", "file",
    "du", "df", "echo", "printf", "pwd", "which", "type", "test", "[", "[[", "diff", "cmp", "date", "ps", "cut", "uniq", "strings", "xxd", "od",
    "hexdump", "md5sum", "sha256sum", "basename", "dirname", "realpath", "readlink", "jq", "sleep", "true", "false", "export", "identify", "ffprobe",
    "pdfinfo", "curl", "xdg-open", "open", "wl-copy", "hyprctl", "kill", "pkill", "pgrep",
}
_GO_AWAY = {"rm", "rmdir", "mv", "trash", "trash-put", "shred", "unlink"}


def touched_paths(text: str, folder: str | None = None) -> tuple[list[str], list[str]]:
    """The paths a command may change or make, and which of them go away as a whole (rm, mv). For undo, so too many is fine."""
    paths: list[str] = []
    whole: list[str] = []
    for command in _commands(_without_heredocs(text)):
        for word in command.writes:
            paths += _paths_of(word, folder)
        if not command.words:
            continue
        program, words = os.path.basename(command.words[0]), command.words[1:]
        if program in ("cd", "pushd"):
            folder = (_paths_of(words[0], folder) or [folder])[0] if words else _home()
            continue
        if program in _ONLY_LOOK or (program == "find" and not {"-delete", "-exec", "-execdir", "-ok", "-okdir"} & set(words)):
            continue
        for word in words:
            found = _paths_of(word.split("=", 1)[1] if word.startswith("-") and "=" in word else word, folder)
            (whole if program in _GO_AWAY or (program == "find" and os.path.isdir(found[0] if found else "")) else paths).extend(found)
    return list(dict.fromkeys(paths)), list(dict.fromkeys(whole))


def _paths_of(word: str, folder: str | None) -> list[str]:
    if not word or word.startswith("-") or "://" in word or len(word) > 4000 or "\n" in word:
        return []
    for name in ("${HOME}", "$HOME"):
        if word.startswith(name):
            word = _home() + word[len(name):]
    word = os.path.expanduser(word)
    if "$" in word or "`" in word or not (word.startswith("/") or folder):
        return []
    path = os.path.normpath(os.path.join(folder or "/", word))
    if any(sign in word for sign in "*?[") and not os.path.lexists(path):
        return sorted(glob.glob(path))[:2000]
    return [path]
