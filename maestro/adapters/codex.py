"""Codex adapter (best effort).

Reads only file NAMES and modification times under the Codex sessions
directory ($CODEX_HOME/sessions, default ~/.codex/sessions). It never opens
a session file, so message content is never read. Symlinks are not followed.
"""

from __future__ import annotations

import os
import stat
import time
from datetime import datetime, timezone
from pathlib import Path

from . import AdapterError

NAME = "codex"
MAX_FILES = 2000
MAX_SESSIONS = 50
MAX_DEPTH = 5
WORKING_SECONDS = 120
IDLE_SECONDS = 3600


def sessions_dir():
    base = os.environ.get("CODEX_HOME")
    root = Path(base) if base else Path.home() / ".codex"
    return root / "sessions"


def _state(age):
    if age < WORKING_SECONDS:
        return "working"
    if age < IDLE_SECONDS:
        return "idle"
    return "stopped"


def list_sessions(root=None, now=None):
    root = Path(root) if root is not None else sessions_dir()
    try:
        st = os.lstat(root)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise AdapterError("cannot read codex sessions dir (%s)" % (exc.strerror or type(exc).__name__)) from exc
    if not stat.S_ISDIR(st.st_mode):
        raise AdapterError("codex sessions path is not a plain directory")
    now = time.time() if now is None else now
    found = []
    seen = 0
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        depth = len(Path(dirpath).parts) - base_depth
        if depth >= MAX_DEPTH:
            dirnames[:] = []
        # Layout is year/month/day: walk newest first so the file cap drops the oldest.
        dirnames[:] = sorted((d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))), reverse=True)
        for fn in sorted(filenames, reverse=True):
            seen += 1
            if seen > MAX_FILES:
                break
            if not fn.endswith((".jsonl", ".json")):
                continue
            full = os.path.join(dirpath, fn)
            try:
                fst = os.lstat(full)
            except OSError:
                continue
            if not stat.S_ISREG(fst.st_mode):
                continue
            found.append((fst.st_mtime, fn))
        if seen > MAX_FILES:
            break
    found.sort(reverse=True)
    out = []
    for mtime, fn in found[:MAX_SESSIONS]:
        stem = fn.rsplit(".", 1)[0]
        out.append({
            "id": stem,
            "engine": NAME,
            "name": stem,
            "state": _state(max(0.0, now - mtime)),
            "cwd_name": "",
            "updated_at": datetime.fromtimestamp(mtime, timezone.utc)
            .replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        })
    return out
