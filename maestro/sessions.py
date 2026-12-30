"""Aggregate sessions from the adapters enabled in config["adapters"].

Adapters are off by default. A failing adapter becomes a problem string,
never an exception for the caller. Every session is normalized: known
keys only, strings trimmed and stripped of control characters, state
mapped to one of working, waiting, idle, stopped, unknown, and cwd_name
reduced to a basename.
"""

from __future__ import annotations

import importlib
import re
import unicodedata

from maestro.adapters import AdapterError

STATES = ("working", "waiting", "idle", "stopped", "unknown")

KNOWN_ADAPTERS = {
    "demo": "maestro.adapters.demo",
    "claude_code": "maestro.adapters.claude_code",
    "codex": "maestro.adapters.codex",
}

MAX_SESSIONS_PER_ADAPTER = 500
MAX_FIELD = 200

_SYNONYMS = {
    "working": "working", "running": "working", "busy": "working", "active": "working",
    "in_progress": "working", "thinking": "working",
    "waiting": "waiting", "blocked": "waiting", "needs_input": "waiting",
    "awaiting_input": "waiting", "needs_you": "waiting", "paused": "waiting",
    "idle": "idle", "ready": "idle",
    "stopped": "stopped", "done": "stopped", "exited": "stopped", "finished": "stopped",
    "terminated": "stopped", "closed": "stopped", "completed": "stopped",
}

_CTRL = re.compile(r"[\x00-\x1f\x7f]")


_INVISIBLE = frozenset(("Cc", "Cf", "Co", "Cn", "Cs"))


def _clean(value, limit=MAX_FIELD):
    """Trim, replace control characters with spaces and drop invisible format characters."""
    if value is None:
        return ""
    text = _CTRL.sub(" ", str(value))
    text = "".join(
        " " if ch in "\u2028\u2029" else ch
        for ch in text
        if ch in "\u2028\u2029" or unicodedata.category(ch) not in _INVISIBLE
    ).strip()
    return text[:limit]


def _problem_text(exc):
    """Describe an adapter failure without leaking paths or other free text."""
    if isinstance(exc, AdapterError):
        text = _clean(exc)
        if text and "/" not in text and "\\" not in text:
            return text
    return type(exc).__name__


def normalize_state(value):
    key = _clean(value, 40).lower().replace("-", "_").replace(" ", "_")
    return _SYNONYMS.get(key, "unknown")


def _basename(value):
    text = _clean(value, 1024).replace("\\", "/").rstrip("/")
    return text.rsplit("/", 1)[-1][:MAX_FIELD]


def normalize(session, engine):
    if not isinstance(session, dict):
        return None
    sid = _clean(session.get("id"))
    if not sid:
        return None
    updated = session.get("updated_at")
    return {
        "id": sid,
        "engine": _clean(session.get("engine")) or engine,
        "name": _clean(session.get("name")) or sid,
        "state": normalize_state(session.get("state")),
        "cwd_name": _basename(session.get("cwd_name")),
        "updated_at": _clean(updated, 64) or None,
    }


def _load(name, registry):
    target = registry[name]
    if isinstance(target, str):
        return importlib.import_module(target)
    return target


def list_sessions(config, registry=None):
    """Return (sessions, problems) for the adapters enabled in config."""
    registry = KNOWN_ADAPTERS if registry is None else registry
    sessions, problems = [], []
    enabled = config.get("adapters") if isinstance(config, dict) else None
    if not isinstance(enabled, list):
        return sessions, problems
    seen = set()
    for name in enabled:
        if not isinstance(name, str) or name in seen:
            continue
        seen.add(name)
        if name not in registry:
            problems.append("unknown adapter: %s" % _clean(name, 64))
            continue
        try:
            mod = _load(name, registry)
            raw = mod.list_sessions()
            if not isinstance(raw, list):
                raise TypeError("list_sessions did not return a list")
        except Exception as exc:  # adapter failures are reported, not raised
            problems.append("adapter %s failed: %s" % (name, _problem_text(exc)))
            continue
        engine = getattr(mod, "NAME", name)
        for item in raw[:MAX_SESSIONS_PER_ADAPTER]:
            s = normalize(item, engine)
            if s is not None:
                sessions.append(s)
    return sessions, problems
