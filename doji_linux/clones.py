"""Instant copies: a copy that shares its data with the original until one of them changes (btrfs, XFS, APFS)."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import fcntl
import functools
import os
from typing import Any

from .branding import IS_MAC

_NO_OWNER_COPY = 0x0002   # CLONE_NOOWNERCOPY, <sys/clonefile.h>
_AT_FDCWD = -2            # <sys/fcntl.h> on macOS


def clone(source: int, target: str) -> bool:
    """Make `target` a clone of an open file. False, and no target, when this disk can't do that."""
    if IS_MAC:
        return _apfs(source, target)
    share: Any = getattr(fcntl, "FICLONE", None)
    if share is None:
        return False
    made = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        fcntl.ioctl(made, share, source)
        return True
    except OSError:
        os.unlink(target)
        return False
    finally:
        os.close(made)


@functools.cache
def _libc() -> Any:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.fclonefileat.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
    return libc


def _apfs(source: int, target: str) -> bool:
    if _libc().fclonefileat(source, _AT_FDCWD, os.fsencode(target), _NO_OWNER_COPY) != 0:
        if ctypes.get_errno() == errno.EEXIST:
            raise FileExistsError(errno.EEXIST, "there is a file already", target)
        return False
    # The clone has the original's permissions and flags. A locked one could never be deleted, and it is for the user only.
    with contextlib.suppress(OSError):
        if os.lstat(target).st_flags:  # type: ignore[attr-defined]
            os.chflags(target, 0)  # type: ignore[attr-defined]
        os.chmod(target, 0o600)
    return True
