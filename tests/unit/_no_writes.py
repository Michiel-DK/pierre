"""Watch what this process writes while a call runs: an audit hook, on only during the call (a test helper).

An audit hook can not be removed, so it is added once per process and does nothing outside a watched call. It records
a file opened for writing anywhere, a directory made, a rename and a temporary file, by this process only, so another
suite running on the same machine can not show up in it. Byte-code caches (``__pycache__``, ``.pyc``) are left out:
a first import may write them, which is the interpreter's doing and not the call's.
"""
from __future__ import annotations

import os
import sys
from typing import Callable, List, Tuple

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_WATCH = {"on": False, "events": []}


def _audit(event, args):
    """Record a write by this process while a run is watched: a file opened for writing, a directory made, a rename."""
    if not _WATCH["on"]:
        return
    if event == "open":
        path, mode, flags = args
        writes = any(c in (mode or "") for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & _WRITE_FLAGS)
        if writes and not str(path).endswith(".pyc") and "__pycache__" not in str(path):
            _WATCH["events"].append((event, str(path)))
    elif event in ("os.mkdir", "os.rename", "os.replace", "shutil.copyfile", "tempfile.mkstemp", "tempfile.mkdtemp"):
        _WATCH["events"].append((event, str(args[0])))


_HOOKED = []


def writes_during(fn: Callable[[], object]) -> List[Tuple[str, str]]:
    """Run ``fn`` and return the writes this process made meanwhile (an audit hook can not be removed: it is added once
    and is a no-op outside a watched call)."""
    if not _HOOKED:
        sys.addaudithook(_audit)
        _HOOKED.append(True)
    _WATCH["events"] = []
    _WATCH["on"] = True
    try:
        fn()
    finally:
        _WATCH["on"] = False
    return list(_WATCH["events"])
