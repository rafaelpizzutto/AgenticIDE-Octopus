"""Board: groups tickets into the six Kanban columns.

A card is the ticket plus "blocked_by" (depends_on entries that are not done)
and "review_ok" (from maestro.review). Column "ready" requires review_ok;
otherwise the card is shown in "in_review".
"""

from __future__ import annotations

from maestro.tickets import STATUSES, now_iso, valid_id

COLUMNS = STATUSES  # requested, running, needs_you, in_review, ready, done


def _review_ok(ticket: dict) -> tuple[bool, str]:
    """Delegate to maestro.review.review_ok; fail closed if it is missing or breaks."""
    try:
        from maestro import review
    except ImportError:
        return False, "review module unavailable"
    try:
        ok, reason = review.review_ok(ticket)
    except Exception as exc:  # untrusted data must never break the board
        return False, f"review check failed ({exc.__class__.__name__})"
    return bool(ok), str(reason)


def effective_status(ticket: dict) -> str:
    """The column a ticket is shown in: "ready" without a valid review shows as "in_review"."""
    status = ticket.get("status") if isinstance(ticket, dict) else None
    if status == "ready" and not _review_ok(ticket)[0]:
        return "in_review"
    return status if status in COLUMNS else ""


def build(tickets, sessions=None) -> dict:
    """Build the board payload: {"columns": {status: [card]}, "problems": [...], "generated_at": iso}."""
    columns: dict[str, list[dict]] = {status: [] for status in COLUMNS}
    problems: list[str] = []
    if not isinstance(tickets, (list, tuple)):
        problems.append("tickets must be a list")
        tickets = []
    if sessions is not None and not isinstance(sessions, (list, tuple)):
        problems.append("sessions must be a list")

    seen: dict[str, dict] = {}
    for index, ticket in enumerate(tickets):
        if not isinstance(ticket, dict):
            problems.append(f"ticket #{index} is not an object, skipped")
            continue
        tid = ticket.get("id")
        if not valid_id(tid):
            problems.append(f"ticket #{index} has an invalid id, skipped")
            continue
        if tid in seen:
            problems.append(f"duplicate ticket id {tid}, kept the first")
            continue
        if ticket.get("status") not in COLUMNS:
            problems.append(f"ticket {tid} has an unknown status, skipped")
            continue
        seen[tid] = ticket

    for tid, ticket in seen.items():
        card = dict(ticket)
        deps = ticket.get("depends_on")
        deps = deps if isinstance(deps, list) else []
        card["depends_on"] = list(deps)
        blocked = []
        for dep in deps:
            other = seen.get(dep) if isinstance(dep, str) else None
            if other is None or other.get("status") != "done":
                blocked.append(dep if isinstance(dep, str) else repr(dep))
        card["blocked_by"] = blocked
        ok, reason = _review_ok(ticket)
        card["review_ok"] = ok
        card["review_reason"] = reason
        column = ticket["status"]
        if column == "ready" and not ok:
            column = "in_review"
        card["column"] = column
        columns[column].append(card)

    return {"columns": columns, "problems": problems, "generated_at": now_iso()}
