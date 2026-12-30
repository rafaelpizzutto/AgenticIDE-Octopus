"""Tickets: one JSON file per ticket in MAESTRO_HOME/tickets/<id>.json.

Ticket files are untrusted input. Loading never follows symlinks, never reads
more than MAX_TICKET_BYTES per file and reports problems instead of raising.
Saving validates first and writes atomically (temp file, fsync, rename).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from maestro.home import _make_private_dir, parse_json, read_small_file, unsafe_reason

ID_RE = re.compile(r"[a-z0-9-]{1,64}")
SHA_RE = re.compile(r"[0-9a-f]{0,64}")
from maestro.review import STATUSES  # single source of truth for the six statuses

# Cc control, Cf format (bidi overrides, zero width), Cs surrogate, Co private use, Cn unassigned.
_BAD_CATEGORIES = frozenset(("Cc", "Cf", "Cs", "Co", "Cn"))
MAX_TICKET_BYTES = 64 * 1024
MAX_TICKETS = 5000
MAX_DEPENDS = 50

# field -> max length for plain string fields
_STR_LIMITS = {
    "title": 200,
    "project": 64,
    "kind": 64,
    "engine": 64,
    "reviewer": 64,
    "built_by": 64,
    "reviewed_by": 64,
    "note": 4000,
}
FIELDS = (
    "id", "title", "project", "kind", "status", "engine", "reviewer", "built_by",
    "reviewed_by", "sha", "reviewed_sha", "depends_on", "created_at", "updated_at", "note",
)


def now_iso() -> str:
    """Current time as ISO 8601 UTC with a Z suffix, second precision."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def valid_id(value) -> bool:
    return isinstance(value, str) and ID_RE.fullmatch(value) is not None


def _check_text(field: str, value, limit: int, multiline: bool) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > limit:
        raise ValueError(f"{field} longer than {limit} characters")
    for ch in value:
        if multiline and ch in "\n\t":
            continue
        if unicodedata.category(ch) in _BAD_CATEGORIES or ch in "\u2028\u2029":
            raise ValueError(f"{field} contains control or invisible formatting characters")
    return value


def _check_time(field: str, value) -> str:
    if not isinstance(value, str) or not value or len(value) > 40:
        raise ValueError(f"{field} must be an ISO 8601 UTC timestamp")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{field} is not ISO 8601") from None
    if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must be UTC")
    return value


def validate(ticket) -> dict:
    """Return a normalized copy of ticket (known fields only) or raise ValueError."""
    if not isinstance(ticket, dict):
        raise ValueError("ticket must be a JSON object")
    tid = ticket.get("id")
    if not valid_id(tid):
        raise ValueError("id must match ^[a-z0-9-]{1,64}$")
    out = {"id": tid}
    for field, limit in _STR_LIMITS.items():
        out[field] = _check_text(field, ticket.get(field), limit, multiline=(field == "note"))
    if not out["title"].strip():
        raise ValueError("title is required")
    status = ticket.get("status", "requested")
    if status not in STATUSES:
        raise ValueError("status must be one of " + ", ".join(STATUSES))
    out["status"] = status
    for field in ("sha", "reviewed_sha"):
        value = ticket.get(field) or ""
        if not isinstance(value, str) or SHA_RE.fullmatch(value) is None:
            raise ValueError(f"{field} must be a lowercase hex string of at most 64 characters")
        out[field] = value
    deps = ticket.get("depends_on") or []
    if not isinstance(deps, list):
        raise ValueError("depends_on must be a list")
    if len(deps) > MAX_DEPENDS:
        raise ValueError(f"depends_on has more than {MAX_DEPENDS} entries")
    clean = []
    for dep in deps:
        if not valid_id(dep):
            raise ValueError("depends_on entries must be valid ticket ids")
        if dep == tid:
            raise ValueError("a ticket cannot depend on itself")
        if dep not in clean:
            clean.append(dep)
    out["depends_on"] = clean
    out["created_at"] = _check_time("created_at", ticket.get("created_at"))
    out["updated_at"] = _check_time("updated_at", ticket.get("updated_at") or out["created_at"])
    return {field: out[field] for field in FIELDS}


def _slug(title: str) -> str:
    text = unicodedata.normalize("NFKD", title or "")
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:48].strip("-") or "ticket"


def new(title: str, project: str = "", kind: str = "") -> dict:
    """Build a new valid ticket in status "requested" (not saved)."""
    stamp = now_iso()
    ticket = {
        "id": f"{_slug(title)}-{secrets.token_hex(3)}",
        "title": title,
        "project": project or "",
        "kind": kind or "",
        "status": "requested",
        "engine": "",
        "reviewer": "",
        "built_by": "",
        "reviewed_by": "",
        "sha": "",
        "reviewed_sha": "",
        "depends_on": [],
        "created_at": stamp,
        "updated_at": stamp,
        "note": "",
    }
    return validate(ticket)


def tickets_dir(home: Path) -> Path:
    return Path(home) / "tickets"


def ticket_path(home: Path, ticket_id: str) -> Path:
    """Path of a ticket file. Raises ValueError for ids that are not valid (no traversal)."""
    if not valid_id(ticket_id):
        raise ValueError("invalid ticket id")
    return tickets_dir(home) / f"{ticket_id}.json"


def _safe_name(name: str) -> str:
    shown = name.encode("ascii", "backslashreplace").decode("ascii")
    return repr(shown[:80])


def load_all(home: Path) -> tuple[list[dict], list[str]]:
    """Load every ticket. Returns (tickets sorted by created_at then id, problems)."""
    problems: list[str] = []
    tickets: list[dict] = []
    tdir = tickets_dir(home)
    reason = unsafe_reason(home) or ("" if tdir.is_symlink() else unsafe_reason(tdir))
    if reason:
        return [], [reason]
    if tdir.is_symlink():
        return [], ["tickets directory is a symlink, refusing to read it"]
    if not tdir.exists():
        return [], []
    if not tdir.is_dir():
        return [], ["tickets path is not a directory"]
    try:
        entries = sorted(os.scandir(tdir), key=lambda e: e.name)
    except OSError as exc:
        return [], [f"cannot list tickets directory ({exc.__class__.__name__})"]
    count = 0
    for entry in entries:
        name = entry.name
        if not name.endswith(".json") or name.startswith("."):
            continue
        stem = name[: -len(".json")]
        if not valid_id(stem):
            problems.append(f"ignored {_safe_name(name)}: file name is not a valid ticket id")
            continue
        if count >= MAX_TICKETS:
            problems.append(f"more than {MAX_TICKETS} tickets, the rest were ignored")
            break
        count += 1
        try:
            if entry.is_symlink():
                raise ValueError("refusing symlink")
            data = read_small_file(Path(entry.path), MAX_TICKET_BYTES)
            ticket = validate(parse_json(data))
            if ticket["id"] != stem:
                raise ValueError("id does not match the file name")
        except (OSError, ValueError) as exc:
            problems.append(f"skipped {name}: {exc}")
            continue
        tickets.append(ticket)
    tickets.sort(key=lambda t: (t["created_at"], t["id"]))
    return tickets, problems


def save(home: Path, ticket: dict, touch: bool = True) -> Path:
    """Validate and atomically write a ticket. touch=True sets updated_at to now."""
    data = dict(ticket) if isinstance(ticket, dict) else ticket
    if touch and isinstance(data, dict):
        data["updated_at"] = now_iso()
    clean = validate(data)
    tdir = tickets_dir(home)
    _make_private_dir(Path(home))
    _make_private_dir(tdir)
    target = ticket_path(home, clean["id"])
    payload = json.dumps(clean, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    if len(payload.encode("utf-8")) > MAX_TICKET_BYTES:
        raise ValueError("ticket too large")
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=tdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target
