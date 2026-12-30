"""Session adapters.

Each adapter module exposes NAME (str) and list_sessions() -> list[dict],
raising an exception on failure. Adapters only LIST sessions. They never
start, stop or talk to an agent.

This package also holds the one subprocess helper used by adapters:
run_fixed() runs a fixed argument list (never a shell), with a timeout and
a hard cap on the amount of output kept.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
import time

DEFAULT_TIMEOUT = 10.0
DEFAULT_MAX_BYTES = 2 * 1024 * 1024

_STATES = ("working", "waiting", "idle", "stopped", "unknown")


class AdapterError(RuntimeError):
    """Raised when an adapter cannot list sessions."""


def run_fixed(argv, timeout=DEFAULT_TIMEOUT, max_bytes=DEFAULT_MAX_BYTES):
    """Run a fixed argv and return its stdout as bytes.

    argv must be a non empty list or tuple of strings. No shell is used,
    stdin is closed and stderr is discarded. Raises AdapterError when the
    program is missing, exceeds the timeout, writes more than max_bytes or
    exits with a non zero status.
    """
    if not isinstance(argv, (list, tuple)) or not argv:
        raise AdapterError("argv must be a non empty list")
    if not all(isinstance(a, str) for a in argv):
        raise AdapterError("argv items must be strings")
    exe = argv[0]
    if os.sep not in exe:
        found = shutil.which(exe)
        if not found:
            raise AdapterError("program not found: %s" % os.path.basename(exe))
        exe = found
    try:
        proc = subprocess.Popen(
            [exe, *argv[1:]],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            close_fds=True,
            start_new_session=True,
        )
    except OSError as exc:
        raise AdapterError("cannot start %s (%s)" % (os.path.basename(argv[0]), exc.strerror or type(exc).__name__)) from exc

    def stop():
        # The whole process group, so a grandchild cannot keep the pipe open.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass

    chunks = []
    state = {"size": 0, "overflow": False}

    def reader():
        while True:
            block = proc.stdout.read(65536)
            if not block:
                break
            room = max_bytes - state["size"]
            if len(block) > room:
                chunks.append(block[:room])
                state["size"] = max_bytes
                state["overflow"] = True
                break
            chunks.append(block)
            state["size"] += len(block)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    deadline = time.monotonic() + timeout
    t.join(timeout)
    timed_out = t.is_alive()
    if timed_out or state["overflow"]:
        stop()
    try:
        # A child that closes stdout and keeps running still has to meet the deadline.
        proc.wait(timeout=max(0.0, deadline - time.monotonic()) if not state["overflow"] else 2)
    except subprocess.TimeoutExpired:
        timed_out = True
        stop()
        proc.wait()
    t.join(1)
    try:
        proc.stdout.close()
    except OSError:
        pass
    if timed_out:
        raise AdapterError("%s timed out after %ss" % (os.path.basename(argv[0]), timeout))
    if state["overflow"]:
        raise AdapterError("%s output exceeded %d bytes" % (os.path.basename(argv[0]), max_bytes))
    if proc.returncode != 0:
        raise AdapterError("%s exited with status %s" % (os.path.basename(argv[0]), proc.returncode))
    return b"".join(chunks)
