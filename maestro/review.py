"""Review gate and ticket state machine.

Pure functions, no I/O. The board uses review_ok() to decide whether a card
may sit in the "ready" column; the CLI uses next_status() to move tickets.
"""

from __future__ import annotations

import re

STATUSES = ("requested", "running", "needs_you", "in_review", "ready", "done")

EVENTS = (
    "start",
    "ask",
    "request_review",
    "request_changes",
    "approve",
    "merge",
    "reopen",
)

# (current status, event) -> new status. Anything not listed is invalid.
TRANSITIONS: dict[tuple[str, str], str] = {
    ("requested", "start"): "running",
    ("requested", "ask"): "needs_you",
    ("running", "ask"): "needs_you",
    ("running", "request_review"): "in_review",
    ("needs_you", "start"): "running",
    ("in_review", "request_changes"): "running",
    ("in_review", "approve"): "ready",
    ("ready", "request_changes"): "running",
    ("ready", "merge"): "done",
    ("done", "reopen"): "requested",
}

# Engine name prefix -> model family. Matched against the normalized name
# (lower case, trimmed). The longest matching prefix wins.
FAMILY_PREFIXES: dict[str, str] = {
    "claude": "anthropic",
    "opus": "anthropic",
    "sonnet": "anthropic",
    "haiku": "anthropic",
    "anthropic": "anthropic",
    "codex": "openai",
    "gpt": "openai",
    "openai": "openai",
    "o1": "openai",
    "o3": "openai",
    "o4": "openai",
    "gemini": "google",
    "google": "google",
    "llama": "meta",
    "mistral": "mistral",
    "codestral": "mistral",
    "qwen": "qwen",
    "deepseek": "deepseek",
    "grok": "xai",
}

_SPLIT = re.compile(r"[\s:/@_.-]+")


def _norm(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().lower()


def model_family(engine: object) -> str:
    """Return the model family of an engine name, or "" if empty.

    Known prefixes map to a vendor family; anything else is its own family,
    named after its first token (for example "local-model-x" -> "local").
    """
    name = _norm(engine)
    if not name:
        return ""
    best = ""
    for prefix in FAMILY_PREFIXES:
        if name.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    if best:
        return FAMILY_PREFIXES[best]
    first = _SPLIT.split(name, maxsplit=1)[0]
    return first or name


def review_ok(ticket: object) -> tuple[bool, str]:
    """Is this ticket validly reviewed? Returns (ok, reason).

    True only if reviewed_by is set, differs from built_by, belongs to another
    model family, and reviewed_sha equals sha (both non empty).
    """
    if not isinstance(ticket, dict):
        return False, "ticket is not an object"
    reviewer = _norm(ticket.get("reviewed_by"))
    builder = _norm(ticket.get("built_by"))
    sha = _norm(ticket.get("sha"))
    reviewed_sha = _norm(ticket.get("reviewed_sha"))
    if not reviewer:
        return False, "no reviewer recorded (reviewed_by is empty)"
    if not builder:
        return False, "builder unknown (built_by is empty)"
    if reviewer == builder:
        return False, "reviewer is the same engine that built it"
    fam_r, fam_b = model_family(reviewer), model_family(builder)
    if fam_r == fam_b:
        return False, f"reviewer and builder are the same model family ({fam_r})"
    if not sha:
        return False, "no commit sha recorded (sha is empty)"
    if not reviewed_sha:
        return False, "no reviewed sha recorded (reviewed_sha is empty)"
    if reviewed_sha != sha:
        return False, "review is stale (reviewed_sha differs from sha)"
    return True, f"reviewed by {reviewer} ({fam_r}) at the current sha"


def next_status(current: str, event: str) -> str:
    """Return the status after applying event. Raises ValueError if invalid."""
    if current not in STATUSES:
        raise ValueError(f"unknown status: {current!r}")
    if event not in EVENTS:
        raise ValueError(f"unknown event: {event!r}")
    try:
        return TRANSITIONS[(current, event)]
    except KeyError:
        allowed = sorted(e for (s, e) in TRANSITIONS if s == current)
        raise ValueError(
            f"event {event!r} is not allowed from {current!r}; allowed: {', '.join(allowed)}"
        ) from None
