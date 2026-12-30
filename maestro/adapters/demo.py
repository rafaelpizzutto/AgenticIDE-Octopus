"""Demo adapter: synthetic sessions only, no subprocess, no file access."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

NAME = "demo"

_SAMPLES = (
    ("demo-1", "claude_code", "Add CSV export to reports", "working", "sample-shop", 2),
    ("demo-2", "codex", "Review login rate limit", "waiting", "sample-api", 9),
    ("demo-3", "claude_code", "Fix flaky date test", "idle", "sample-shop", 45),
    ("demo-4", "codex", "Refactor settings page", "stopped", "sample-dashboard", 300),
)


def list_sessions():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    out = []
    for sid, engine, name, state, cwd, minutes in _SAMPLES:
        out.append({
            "id": sid,
            "engine": engine,
            "name": name,
            "state": state,
            "cwd_name": cwd,
            "updated_at": (now - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z"),
        })
    return out
