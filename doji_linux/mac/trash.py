"""The user's trash on macOS, through the system's own call: it picks the right trash for the disk and a free name."""

from __future__ import annotations

import ctypes
import os
from typing import Any


def _objc() -> Any:
    ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = (ctypes.c_char_p,)
    return objc


def trash(path: str) -> str:
    """Move a file or folder to the trash. Returns where it is now."""
    objc = _objc()

    def send(to: Any, what: bytes, *args: Any, kinds: tuple[Any, ...] = (), gives: Any = ctypes.c_void_p) -> Any:
        call = ctypes.CFUNCTYPE(gives, ctypes.c_void_p, ctypes.c_void_p, *kinds)(("objc_msgSend", objc))
        return call(to, objc.sel_registerName(what), *args)

    raw = os.fsencode(os.path.abspath(path))
    pool = send(objc.objc_getClass(b"NSAutoreleasePool"), b"new")
    try:
        folder = os.path.isdir(path) and not os.path.islink(path)
        url = send(
            objc.objc_getClass(b"NSURL"), b"fileURLWithFileSystemRepresentation:isDirectory:relativeToURL:", raw, folder, None,
            kinds=(ctypes.c_char_p, ctypes.c_bool, ctypes.c_void_p),
        )
        place, problem = ctypes.c_void_p(), ctypes.c_void_p()
        files = send(objc.objc_getClass(b"NSFileManager"), b"defaultManager")
        done = send(
            files, b"trashItemAtURL:resultingItemURL:error:", url, ctypes.byref(place), ctypes.byref(problem),
            kinds=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p), gives=ctypes.c_bool,
        )
        if not done:
            why = send(problem, b"localizedDescription") if problem else None
            said = send(why, b"UTF8String", gives=ctypes.c_char_p) if why else None
            raise OSError((said or b"the trash didn't take it").decode("utf-8", "replace"))
        now = send(place, b"fileSystemRepresentation", gives=ctypes.c_char_p) if place else None
        return os.fsdecode(now) if now else ""
    finally:
        send(pool, b"drain", gives=None)
