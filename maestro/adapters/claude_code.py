"""Claude Code adapter.

Runs the fixed command `claude agents --json --all` (list only) with a
timeout and an output cap, then maps whatever JSON it returns to sessions.
The output is untrusted: unknown shapes are tolerated, fields are trimmed.
"""

from __future__ import annotations

import json

from . import AdapterError, run_fixed

NAME = "claude_code"
ARGV = ("claude", "agents", "--json", "--all")
TIMEOUT = 10.0
MAX_BYTES = 2 * 1024 * 1024
MAX_SESSIONS = 500

_ID_KEYS = ("id", "session_id", "sessionId", "agent_id", "agentId", "name")
# Only explicit names: never description or summary, which derive from conversation content.
_NAME_KEYS = ("name", "title", "id")
_STATE_KEYS = ("state", "status")
_CWD_KEYS = ("cwd", "cwd_name", "workdir", "directory")
_TIME_KEYS = ("updated_at", "updatedAt", "last_activity", "lastActivity",
              "last_active", "lastActive", "modified", "mtime", "startedAt", "started_at")


def _pick(item, keys):
    for k in keys:
        v = item.get(k)
        if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
            return str(v)
    return None


def parse(raw):
    """Map raw JSON bytes or text to a list of session dicts."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise AdapterError("claude agents returned invalid JSON") from exc
    if isinstance(data, dict):
        for key in ("agents", "sessions", "items", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            raise AdapterError("claude agents JSON has no list of agents")
    if not isinstance(data, list):
        raise AdapterError("claude agents JSON is not a list")
    out = []
    for item in data[:MAX_SESSIONS]:
        if not isinstance(item, dict):
            continue
        sid = _pick(item, _ID_KEYS)
        if not sid:
            continue
        out.append({
            "id": sid,
            "engine": NAME,
            "name": _pick(item, _NAME_KEYS) or sid,
            "state": _pick(item, _STATE_KEYS) or "unknown",
            "cwd_name": _pick(item, _CWD_KEYS) or "",
            "updated_at": _pick(item, _TIME_KEYS),
        })
    return out


def list_sessions():
    return parse(run_fixed(list(ARGV), timeout=TIMEOUT, max_bytes=MAX_BYTES))
