"""Undo for files: what an agent moved, renamed, changed, deleted or made can be put back.

Agents work on files with their own tools, so the action log never sees it. Instead Doji copies before and compares after:
- Before a job it looks through the user's folders, the ones the request names first, and makes instant copies of the files
  (a copy that shares its data with the original, see clones.py). On other disks only small files are copied.
- Claude Code's own edits and commands also go past guard_hook.py, which copies what they name, wherever it is.
- After the job Doji looks again. Copies of what stayed the same go away at once; the rest stays for a week.

Putting back never destroys anything: what it replaces or takes away goes to the trash, and a file that changed again after
the job stays as it is. Other programs' changes in the same folders during the job can't be told apart from the agent's.

A folder Doji may not read (macOS asks the user about some) or didn't get to counts as unknown, never as empty: what is in it
later was not made by the job.

Everything is in ~/.local/share/doji/undo/<job>/, for the user's eyes only.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote

from .branding import IS_MAC, data_dir, folders_allowed_path
from .clones import clone

KEEP_SECONDS = 7 * 86400
KEEP_JOBS = 30
KEEP_BYTES = 10 * 1024**3   # and never more than a tenth of the free space; the newest job always stays

# Looking before a job. Folders the request names get more time than the others.
LOOK_SECONDS, LOOK_NAMED_SECONDS = 1.0, 8.0
LOOK_AGAIN_SECONDS = 10.0
# A folder may not answer at all: a sleeping server, or a Mac that waits for the user to allow it. The job doesn't wait longer.
NO_ANSWER_SECONDS = 4.0
MAX_FILES = 40_000
# Where a copy can't share its data, it costs time and space.
PLAIN_FILE_BYTES, PLAIN_JOB_BYTES = 20 * 1024**2, 200 * 1024**2

USER_FOLDERS = ("Desktop", "Downloads", "Documents", "Pictures", "Movies" if IS_MAC else "Videos", "Music", "Projects", ".config/hypr")
# macOS asks the user before a program may look into these, and the program waits for the answer.
ASKS_FIRST = ("Desktop", "Documents", "Downloads")
# Anyone can fill these again.
REBUILT = {"node_modules", "__pycache__", "venv", "target", "dist", "build"}
# What apps keep for themselves: one thing to the user, thousands of files inside.
APP_OWNED = re.compile(r"\.(?:app|photoslibrary|musiclibrary|tvlibrary|fcpbundle|sparsebundle)$", re.IGNORECASE)
IN_THE_CLOUD = 0x40000000   # SF_DATALESS: only the name is on this Mac, and reading would download the rest
# Downloads that aren't finished, and what editors keep while a file is open.
PASSING = re.compile(r"\.(?:crdownload|part|partial|tmp|swp|lock)$|^\.~lock|^~\$|~$", re.IGNORECASE)
_PATH = re.compile(r"(?:^|[\s\"'(])((?:~|/)[^\s\"'(),;]*)")

Sign = list[int]   # size, time of the last change, inode: the same file with the same content


def _sign(st: os.stat_result) -> Sign:
    return [st.st_size, st.st_mtime_ns, st.st_ino]


def look_at(path: str) -> Sign | None:
    try:
        return _sign(os.lstat(path))
    except OSError:
        return None


class Copier:
    """Copies files into one folder, instantly where the disk can."""

    def __init__(self, folder: Path, name: str = "f") -> None:
        self.folder, self.name = folder, name
        self._count = 0
        self._plain_left = PLAIN_JOB_BYTES
        self._no_clones: set[int] = set()

    def copy(self, path: str, st: os.stat_result) -> str:
        """The name of the copy, or "" when there is none."""
        self._count += 1
        name = f"{self.name}{self._count}"
        target = str(self.folder / name)
        try:
            source = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return ""
        try:
            if st.st_dev not in self._no_clones:
                if clone(source, target):
                    return name
                self._no_clones.add(st.st_dev)
            if st.st_size > min(PLAIN_FILE_BYTES, self._plain_left) or getattr(st, "st_flags", 0) & IN_THE_CLOUD:
                return ""
            self._plain_left -= st.st_size
            made = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with open(source, "rb", closefd=False) as reader, open(made, "wb") as writer:
                shutil.copyfileobj(reader, writer)
            return name
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(target)
            return ""
        finally:
            os.close(source)


@dataclass
class Seen:
    """Files and folders as they were at one moment."""

    files: dict[str, dict[str, Any]] = field(default_factory=dict)   # path -> sign, mode, and copy or link
    folders: dict[str, list[int]] = field(default_factory=dict)      # path -> inode, mode; looked through completely
    skipped: dict[str, int] = field(default_factory=dict)            # path -> inode; there, but not looked into
    absent: list[str] = field(default_factory=list)                  # where a command may have put something
    over: bool = False                                               # nothing is added anymore
    lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)

    def as_json(self) -> dict[str, Any]:
        return {"files": self.files, "folders": self.folders, "skipped": self.skipped, "absent": self.absent}

    def add_earlier(self, earlier: dict[str, Any]) -> None:
        """Put what was seen before this on top: the first look at a file is how it was."""
        for key in ("files", "folders", "skipped"):
            setattr(self, key, {**getattr(self, key), **earlier.get(key, {})})
        for path in earlier.get("absent", []):
            self.files.pop(path, None)
            self.folders.pop(path, None)
            self.skipped.pop(path, None)
        self.absent = sorted({p for p in self.absent if p not in self.files} | set(earlier.get("absent", [])))
        self.skipped = {p: ino for p, ino in self.skipped.items() if p not in self.folders}


def _entry(path: str, st: os.stat_result, copier: Copier | None) -> dict[str, Any] | None:
    if stat.S_ISLNK(st.st_mode):
        try:
            return {"sign": _sign(st), "mode": 0, "link": os.readlink(path)}
        except OSError:
            return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return {"sign": _sign(st), "mode": stat.S_IMODE(st.st_mode), **({"copy": copier.copy(path, st)} if copier else {})}


def _counts(path: str, home: str) -> bool:
    folder, name = os.path.split(path)
    return not PASSING.search(name) and not (name.startswith(".") and folder == home)


def _not_the_users(name: str, folder: str, home: str) -> bool:
    if APP_OWNED.search(name):
        return True
    # On a Mac these are the Music, TV and Photo Booth apps' own, and macOS asks before another program looks.
    return IS_MAC and (name == "Photo Booth Library" or os.path.join(folder, name) in {os.path.join(home, p) for p in ("Library", "Music/Music", "Movies/TV")})


def look(
    roots: Iterable[str], copier: Copier | None, *, seconds: float, seen: Seen | None = None, hidden: bool = False,
    leave_out: Iterable[str] = (), not_into: Iterable[int] = (), home: str = "", max_files: int = MAX_FILES,
) -> Seen:
    """Look through folders, the nearest first, until everything is seen or the time is up.

    Hidden files right in the `home` folder are left out: other programs write to them all the time.
    """
    seen = seen or Seen()
    until = time.monotonic() + seconds
    leave_out, not_into = set(leave_out), set(not_into)
    waiting: deque[tuple[str, int]] = deque()
    for root in roots:
        try:
            st = os.lstat(root)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            waiting.append((root, st.st_dev))
        elif root not in seen.files and (one := _entry(root, st, copier)):
            seen.files[root] = one
    while waiting:
        folder, disk = waiting.popleft()
        if folder in seen.folders or folder in leave_out:
            continue
        try:
            here = os.lstat(folder)
        except OSError:
            continue
        seen.skipped.setdefault(folder, here.st_ino)
        if time.monotonic() > until or len(seen.files) >= max_files or here.st_ino in not_into:
            continue
        try:
            entries = list(os.scandir(folder))
        except FileNotFoundError:
            seen.skipped.pop(folder, None)
            continue
        except OSError:
            continue   # Doji may not look into it
        inside: dict[str, dict[str, Any]] = {}
        later: dict[str, int] = {}
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            dotted = entry.name.startswith(".")
            if stat.S_ISDIR(st.st_mode):
                # Another disk may be slow or asleep, so it is looked at only when the request names it.
                if entry.name in REBUILT or (dotted and not hidden) or st.st_dev != disk or _not_the_users(entry.name, folder, home):
                    if entry.path not in seen.folders:
                        seen.skipped.setdefault(entry.path, st.st_ino)
                elif entry.path not in seen.folders and entry.path not in leave_out:
                    waiting.append((entry.path, disk))
                    later[entry.path] = st.st_ino   # not looked into yet
            elif _counts(entry.path, home) and entry.path not in seen.files:
                if (one := _entry(entry.path, st, copier)) is not None:
                    inside[entry.path] = one
        # Only now: should something go wrong halfway, the folder stays one that wasn't looked through.
        with seen.lock:
            if seen.over:
                return seen
            seen.files.update(inside)
            seen.folders[folder] = [here.st_ino, stat.S_IMODE(here.st_mode)]
            seen.skipped.pop(folder, None)
            for path, ino in later.items():
                seen.skipped.setdefault(path, ino)
    return seen


def compare(before: Seen, now: Seen, same: Callable[[dict[str, Any], str], bool]) -> tuple[list[dict[str, Any]], int]:
    """What has to happen to get from now back to before, in that order, and how much of it can't be put back."""
    back: list[dict[str, Any]] = []
    lost = 0
    # A folder that was moved or renamed: the same inode at another place. Only the outermost counts.
    old_places = {ino: path for path, (ino, _mode) in before.folders.items()} | {ino: path for path, ino in before.skipped.items()}
    new_places = {ino: path for path, (ino, _mode) in now.folders.items()} | {ino: path for path, ino in now.skipped.items()}
    known = before.folders.keys() | before.skipped.keys()
    there = now.folders.keys() | now.skipped.keys()
    moved: dict[str, str] = {}

    def was_at(path: str) -> str:
        """Where this would be without the moved folders."""
        for old, new in sorted(moved.items(), key=lambda item: -len(item[1])):
            if path == new or path.startswith(new + "/"):
                return old + path[len(new):]
        return path

    for ino, old in sorted(old_places.items(), key=lambda item: item[1]):
        new = new_places.get(ino)
        if new and new != old and old not in there and new not in known and was_at(new) != old:
            back.append({"do": "move", "from": was_at(new), "to": old, "folder": True})
            moved[old] = new

    files = {was_at(p): one for p, one in now.files.items()}
    folders = {was_at(p) for p in now.folders}
    really = {was_at(p): p for p in now.files}
    gone = [p for p in before.files if p not in files]
    fresh = [p for p in files if p not in before.files]
    by_inode = {files[p]["sign"][2]: p for p in fresh}
    made: list[dict[str, Any]] = []
    for path in gone:
        was = before.files[path]
        new = by_inode.get(was["sign"][2])
        if new and files[new]["sign"] == was["sign"]:
            fresh.remove(new)
            del by_inode[was["sign"][2]]
            made.append({"do": "move", "from": new, "to": path, "now": files[new]["sign"]})
        elif was.get("copy") or was.get("link"):
            made.append({"do": "restore", "to": path, **{k: was[k] for k in ("copy", "link", "mode", "sign") if k in was}})
        else:
            lost += 1
    for path, was in before.files.items():
        is_now = files.get(path)
        if is_now is None or is_now["sign"] == was["sign"] or is_now.get("link") == was.get("link", ""):
            continue
        if was.get("copy") and is_now["sign"][0] == was["sign"][0] and same(was, really[path]):
            continue   # only saved again
        if was.get("copy") or was.get("link"):
            made.append({"do": "restore", "to": path, "now": is_now["sign"], **{k: was[k] for k in ("copy", "link", "mode", "sign") if k in was}})
        else:
            lost += 1
    made += [{"do": "remove", "from": path, "now": files[path]["sign"]} for path in fresh]
    missing = sorted(p for p in before.folders if p not in folders and p not in {was_at(s) for s in now.skipped})
    back += [{"do": "folder", "to": p, "mode": before.folders[p][1]} for p in missing]
    # First out of the way what is new, then back what was there.
    order = {"remove": 0, "move": 1, "restore": 2}
    back += sorted(made, key=lambda one: order[one["do"]])
    new_folders = {p for p in folders if p not in known}
    # A whole new project comes with folders Doji doesn't look into (.git): they go with it.
    for path, ino in now.skipped.items():
        if ino not in old_places and os.path.dirname(path) in new_folders:
            top = os.path.dirname(path)
            while os.path.dirname(top) in new_folders:
                top = os.path.dirname(top)
            back.append({"do": "tree", "from": path, "top": top})
    back += [{"do": "unfolder", "from": p} for p in sorted(new_folders, reverse=True)]
    # What Doji never looked into can't come back once it is gone. What moved along is fine.
    for path, ino in before.skipped.items():
        if ino not in new_places and not os.path.lexists(path) and os.path.basename(path) not in REBUILT:
            lost += os.path.basename(path) == ".git" or not os.path.lexists(os.path.dirname(path))
    return back, lost


def _names(paths: list[str], what: str) -> str:
    return os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)} {what}"


def describe(back: list[dict[str, Any]], lost: int = 0) -> str:
    """The job in the words of the Activity page: "Moved 12 files, changed notes.txt"."""
    moved = [one["to"] for one in back if one["do"] == "move"]
    changed = [one["to"] for one in back if one["do"] == "restore" and "now" in one]
    deleted = [one["to"] for one in back if one["do"] == "restore" and "now" not in one]
    made = [one["from"] for one in back if one["do"] == "remove"]
    # A file that moved and changed is a new one at another place, but the user knows it by its name.
    for path in list(made):
        if same := next((p for p in deleted if os.path.basename(p) == os.path.basename(path)), None):
            made.remove(path)
            deleted.remove(same)
            changed.append(path)
    parts = []
    for verb, paths in (("moved", moved), ("changed", changed), ("deleted", deleted), ("made", made)):
        if paths:
            parts.append(f"{verb} {_names(paths, 'files')}")
    if not parts:
        folders = [one.get("to") or one["from"] for one in back if one["do"] in ("folder", "unfolder")]
        if folders:
            parts.append(f"changed {_names(folders, 'folders')}")
    said = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else "changed files"
    said = said[0].upper() + said[1:]
    return f"{said} ({lost} can't be put back)" if lost else said


def trash(path: str) -> None:
    """Move a file to the user's trash, where every file manager finds it."""
    if IS_MAC:
        from .mac.trash import trash as to_mac_trash

        to_mac_trash(path)
        return
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Trash"
    (base / "files").mkdir(parents=True, exist_ok=True, mode=0o700)
    (base / "info").mkdir(parents=True, exist_ok=True, mode=0o700)
    stem, ending = os.path.splitext(os.path.basename(path))
    for number in range(1, 10_000):
        name = f"{stem}{'' if number == 1 else f'.{number}'}{ending}"
        try:
            note = os.open(base / "info" / f"{name}.trashinfo", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(note, "w") as fh:
            fh.write(f"[Trash Info]\nPath={quote(path)}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
        if not os.path.lexists(base / "files" / name):
            try:
                shutil.move(path, base / "files" / name)
                return
            except OSError:
                (base / "info" / f"{name}.trashinfo").unlink(missing_ok=True)
                raise
    raise OSError("the trash is full")


class FileJob:
    """One job: the copies made before it, and after it the steps that put everything back."""

    def __init__(self, keeper: FileKeeper, folder: Path, roots: list[str], before: Seen, looking: threading.Thread, leave_out: set[str]) -> None:
        self._keeper, self.folder, self._roots, self._before = keeper, folder, roots, before
        self._looking, self._leave_out = looking, leave_out

    def finish(self, label: str = "") -> dict[str, Any] | None:
        """Look again. The record of what changed, or None when nothing did (and then nothing is kept)."""
        self._looking.join(NO_ANSWER_SECONDS)
        with self._before.lock:
            self._before.over = True   # what still hangs stays unknown
        with self._keeper._lock:
            self._keeper._open.discard(self.folder.name)
        try:
            record = self._compare(label)
        except (OSError, ValueError, RecursionError):
            record = None
        if record is None:
            shutil.rmtree(self.folder, ignore_errors=True)
        return record

    def _compare(self, label: str) -> dict[str, Any] | None:
        before = self._before
        hooked = Seen()
        for note in sorted(self.folder.glob("hook-*.json"), reverse=True):
            with contextlib.suppress(OSError, ValueError):
                hooked.add_earlier(json.loads(note.read_text()))
        named = [p for p in (*hooked.files, *hooked.folders, *hooked.absent) if p not in before.files and p not in before.folders]
        earlier = before.as_json()
        # In a folder Doji had looked through, what only the hook saw was made during the job.
        earlier["absent"] = [
            p for p in named
            if os.path.dirname(p) in before.folders and p not in before.skipped and _counts(p, self._keeper.home)
        ]
        hooked.add_earlier(earlier)
        before = hooked
        not_into = set(before.skipped.values())
        # Where the look before didn't get to, nothing is known, so nothing there counts as new.
        roots = [p for p in self._roots if p in before.folders or p in before.files]
        now = look(
            roots, None, seconds=LOOK_AGAIN_SECONDS, not_into=not_into, leave_out=self._leave_out,
            home=self._keeper.home, max_files=MAX_FILES * 2,
        )
        # What the hook saw may be hidden, or somewhere else.
        look([p for p in named if p not in now.files], None, seconds=LOOK_AGAIN_SECONDS, seen=now, hidden=True, not_into=not_into)
        unfinished = {p for p in now.skipped if p in before.folders}   # the time was up: nothing is known about these
        if unfinished:
            for known in (before.files, before.folders):
                for path in [p for p in known if any(p.startswith(u + "/") for u in unfinished)]:
                    del known[path]  # type: ignore[attr-defined]
        back, lost = compare(before, now, lambda was, path: self._same(str(was["copy"]), path))
        if not back and not lost:
            return None
        used = {one["copy"] for one in back if one.get("copy")}
        for copy in self.folder.iterdir():
            if copy.name not in used:
                copy.unlink(missing_ok=True)
        record = {
            "id": self.folder.name, "label": label[:160], "at": time.time(), "lost": lost, "back": back, "description": describe(back, lost),
        }
        self._keeper._save(self.folder, record)
        return record

    def _same(self, copy: str, path: str) -> bool:
        try:
            with open(self.folder / copy, "rb") as a, open(path, "rb") as b:
                while True:
                    one, two = a.read(1 << 20), b.read(1 << 20)
                    if one != two:
                        return False
                    if not one:
                        return True
        except OSError:
            return False


class FileKeeper:
    """Keeps copies of files around each job, and puts them back when the user asks."""

    def __init__(self, folder: Path | None = None, home: Path | None = None, to_trash: Callable[[str], None] = trash) -> None:
        self.folder = folder or data_dir() / "undo"
        self.home = str(home or Path.home())
        self._trash = to_trash
        self._lock = threading.RLock()
        self._open: set[str] = set()
        self.leave_out = {str(self.folder)}

    # -- before and after a job ----------------------------------------------------------------

    def named(self, request: str) -> list[str]:
        """The folders and files a request names, by path or by the name of a folder in the home folder."""
        found = []
        for path in _PATH.findall(request):
            path = os.path.normpath(self.home + path[1:] if path.startswith("~") else path).rstrip(".:!?")
            if path.startswith(self.home + "/") and os.path.lexists(path):
                found.append(os.path.realpath(path))
        words = set(re.findall(r"[\w-]+", _PATH.sub(" ", request).lower()))
        try:
            for entry in os.scandir(self.home):
                name = entry.name.lower()
                if not name.startswith(".") and entry.is_dir() and (name in words or name.removesuffix("s") in words):
                    found.append(os.path.realpath(entry.path))
        except OSError:
            pass
        return list(dict.fromkeys(found))

    def begin(self, request: str, workspace: str = "", *, look_around: bool = True, meanwhile: bool = False) -> FileJob | None:
        """Copy what the job may change. None when there is no place for copies.

        `meanwhile`: the folders the request doesn't name are copied while the agent starts, which takes longer than this.
        """
        name = f"{int(time.time())}-{uuid.uuid4().hex[:6]}"
        folder = self.folder / name
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            folder.mkdir(mode=0o700)
        except OSError:
            return None
        with self._lock:
            self._open.add(name)
        self.tidy()
        named = self.named(request) if look_around else []
        work = os.path.realpath(os.path.expanduser(workspace)) if workspace else ""
        # The top of the home folder comes last, so its other folders get what is left of the time.
        others = [*([work] if work and work != os.path.realpath(self.home) else []), *(os.path.join(self.home, f) for f in USER_FOLDERS), self.home]
        others = [p for p in dict.fromkeys(others) if os.path.isdir(p) and not os.path.islink(p)] if look_around else []
        leave_out = self.leave_out | {os.path.join(self.home, f) for f in ASKS_FIRST if IS_MAC and not folders_allowed_path().exists()}
        # What the request names is looked at in any case: then the user knows what macOS asks about.
        leave_out -= set(named)
        others = [p for p in others if p not in leave_out]
        copier, seen = Copier(folder), Seen()
        try:
            look(named, copier, seconds=LOOK_NAMED_SECONDS, seen=seen, leave_out=self.leave_out)
        except Exception:  # noqa: BLE001 - what was seen so far still counts, and the job goes on
            pass

        def rest() -> None:
            try:
                look(others, copier, seconds=LOOK_SECONDS, seen=seen, leave_out=leave_out, home=self.home)
            except Exception:  # noqa: BLE001 - see above
                pass
            finally:
                with contextlib.suppress(OSError):
                    (folder / "looked.part").write_text(json.dumps([*seen.folders, *seen.files]))
                    os.replace(folder / "looked.part", folder / "looked.json")

        looking = threading.Thread(target=rest, name="doji-copies", daemon=True)
        looking.start()
        if not meanwhile:
            looking.join(NO_ANSWER_SECONDS)
        return FileJob(self, folder, [*named, *others], seen, looking, leave_out)

    # -- putting back -----------------------------------------------------------------------------

    def put_back(self, name: str) -> dict[str, Any]:
        """Undo one job. What worked is forgotten, so trying again does only the rest."""
        folder = self.folder / os.path.basename(name)
        try:
            record = json.loads((folder / "job.json").read_text())
        except (OSError, ValueError):
            return {"ok": False, "summary": "The copies of these files are gone. Doji keeps them for a week."}
        left: list[dict[str, Any]] = []
        troubles: list[str] = []
        done = 0
        for one in record["back"]:
            try:
                kept = one["do"] == "tree" and any(str(l.get("from") or l["to"]).startswith(one["top"] + "/") for l in left)
                trouble = "something in it changed since" if kept else self._step(folder, one)
            except OSError as exc:
                trouble = exc.strerror or str(exc)
            if trouble:
                left.append(one)
                troubles.append(f"{os.path.basename(one.get('to') or one['from'])} ({trouble})")
            elif one["do"] not in ("folder", "unfolder", "tree"):
                done += 1
        if not left:
            shutil.rmtree(folder, ignore_errors=True)
            return {"ok": True, "summary": "Every file is back as it was."}
        record["back"] = left
        self._save(folder, record)
        more = f" and {len(troubles) - 3} more" if len(troubles) > 3 else ""
        return {"ok": False, "summary": f"{done} back as before, {len(left)} left alone: {', '.join(troubles[:3])}{more}"}

    def _step(self, folder: Path, one: dict[str, Any]) -> str:
        """One step back. Returns why not, or "" when it is done."""
        source, target = str(one.get("from") or ""), str(one.get("to") or "")
        if one["do"] == "unfolder":
            with contextlib.suppress(OSError):   # the user put something in it, so it stays
                os.rmdir(source)
            return ""
        if one["do"] == "tree":
            if os.path.lexists(source):
                self._trash(source)
            return ""
        if one["do"] == "folder":
            os.makedirs(target, exist_ok=True)
            os.chmod(target, one["mode"])
            return ""
        if one["do"] == "remove":
            now = look_at(source)
            if now is not None and now != one["now"]:
                return "changed since"
            if now is not None:
                self._trash(source)
            return ""
        if one["do"] == "move":
            if not os.path.lexists(source):
                return "not there anymore"
            if "now" in one and look_at(source) != one["now"]:
                return "changed since"
            # On most Macs "a.txt" and "A.txt" are one file, so giving the old name back finds itself there.
            if os.path.lexists(target) and not (source.lower() == target.lower() and os.path.samefile(source, target)):
                return "something else is there now"
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.rename(source, target)
            return ""
        now = look_at(target)
        if now is not None and now != one.get("now"):
            return "changed since" if "now" in one else "something else is there now"
        os.makedirs(os.path.dirname(target), exist_ok=True)
        # Ready next to its place first, so a full disk can't cost the file that is there.
        ready = os.path.join(os.path.dirname(target), f".doji-{uuid.uuid4().hex[:8]}.tmp")
        try:
            if "link" in one:
                os.symlink(one["link"], ready)
            else:
                self._copy_back(folder / one["copy"], ready)
                os.chmod(ready, one["mode"])
                os.utime(ready, ns=(time.time_ns(), one["sign"][1]))
            if now is not None:
                self._trash(target)
            os.rename(ready, target)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(ready)
        return ""

    @staticmethod
    def _copy_back(copy: Path, target: str) -> None:
        with open(copy, "rb") as reader:
            if not clone(reader.fileno(), target):
                with open(target, "xb") as writer:
                    shutil.copyfileobj(reader, writer)

    # -- what is kept -------------------------------------------------------------------------------

    @staticmethod
    def _save(folder: Path, record: dict[str, Any]) -> None:
        handle, made = tempfile.mkstemp(dir=folder, prefix="job-")
        with os.fdopen(handle, "w") as fh:
            json.dump(record, fh)
        os.replace(made, folder / "job.json")

    def jobs(self) -> list[dict[str, Any]]:
        """What can still be put back, the oldest first."""
        found = []
        for note in self.folder.glob("*/job.json"):
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                record = json.loads(note.read_text())
                found.append({k: record[k] for k in ("id", "label", "at", "description")})
        return sorted(found, key=lambda one: one["at"])

    def tidy(self) -> None:
        """Let go of old copies, and of a job that was cut off with the computer."""
        with self._lock:
            kept = sorted((f for f in self.folder.glob("*-*") if f.is_dir() and f.name not in self._open), key=lambda f: f.name, reverse=True)
        try:
            room = min(KEEP_BYTES, shutil.disk_usage(self.folder).free // 10)
        except OSError:
            room = KEEP_BYTES
        used = 0
        for number, folder in enumerate(kept):
            with contextlib.suppress(OSError, ValueError):
                used += sum(f.stat().st_size for f in folder.iterdir())
                old = time.time() - float(folder.name.split("-")[0]) > KEEP_SECONDS
                if old or number >= KEEP_JOBS or (number and used > room) or not (folder / "job.json").exists():
                    shutil.rmtree(folder, ignore_errors=True)

    def forget(self) -> None:
        with self._lock:
            for folder in self.folder.glob("*-*"):
                if folder.is_dir() and folder.name not in self._open:
                    shutil.rmtree(folder, ignore_errors=True)


def keep_now(folder: Path, paths: Iterable[str], whole: Iterable[str] = ()) -> None:
    """From the hook, just before a command or an edit: copy what it names, unless Doji already has it.

    `whole` are the folders that go away or move, so what is hidden in them counts too.
    """
    until = time.monotonic() + LOOK_SECONDS * 4
    while not (folder / "looked.json").exists() and time.monotonic() < until:
        time.sleep(0.02)   # Doji is still copying, so this step has to wait
    try:
        looked = set(json.loads((folder / "looked.json").read_text()))
    except (OSError, ValueError):
        looked = set()
    for note in folder.glob("hook-*.json"):
        with contextlib.suppress(OSError, ValueError):
            earlier = json.loads(note.read_text())
            looked |= {*earlier["files"], *earlier["folders"], *earlier["absent"]}
    home = str(Path.home())
    there, absent = [], []
    whole = set(whole)
    for path in dict.fromkeys([*paths, *whole]):
        if path in ("/", home, os.path.dirname(home)) or path.startswith(("/dev/", "/proc/", "/sys/", "/run/", str(folder.parent))):
            continue
        if os.path.lexists(path):
            if path not in looked or path in whole:
                there.append(path)
        elif path not in looked and os.path.isdir(os.path.dirname(path)):
            absent.append(path)
    if not there and not absent:
        return
    number = f"{time.time_ns()}-{os.getpid()}"
    seen = look(there, Copier(folder, f"h{number}-"), seconds=LOOK_NAMED_SECONDS, hidden=True, max_files=MAX_FILES // 2)
    seen.absent = absent
    made = folder / f"hook-{number}.json"
    made.with_suffix(".part").write_text(json.dumps(seen.as_json()))
    os.replace(made.with_suffix(".part"), made)
