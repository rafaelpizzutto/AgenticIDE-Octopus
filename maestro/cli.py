"""Command line interface for AgenticIDE Octopus.

Subcommands: init [--demo], new, list, move, suggest, serve, doctor, --version.
The CLI only edits ticket files in MAESTRO_HOME. It never runs agent work.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import sys
from datetime import datetime, timezone

from maestro import VERSION
from maestro.review import EVENTS  # single source of truth for review events

SHA_ARG_RE = re.compile(r"[0-9a-f]{4,64}")

# Synthetic demo tickets. Fictional projects only.
DEMO_TICKETS = [
    {"title": "Add dark mode toggle to settings page", "project": "demo-notes",
     "status": "requested"},
    {"title": "Fix flaky date parsing test", "project": "demo-notes",
     "status": "running", "built_by": "claude"},
    {"title": "Plan the cache eviction approach", "project": "demo-shop",
     "status": "needs_you", "built_by": "codex",
     "note": "Waiting for a decision between LRU and TTL."},
    {"title": "Refactor checkout form validation", "project": "demo-shop",
     "status": "in_review", "built_by": "claude", "sha": "a1b2c3d"},
    {"title": "Add CSV export to reports", "project": "demo-shop",
     "status": "ready", "built_by": "codex", "reviewed_by": "claude",
     "sha": "d4e5f6a", "reviewed_sha": "d4e5f6a"},
    {"title": "Write onboarding docs", "project": "demo-notes",
     "status": "done", "built_by": "claude", "reviewed_by": "codex",
     "sha": "0f1e2d3", "reviewed_sha": "0f1e2d3"},
]


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _err(msg: str) -> None:
    print(f"maestro: {msg}", file=sys.stderr)


def _apply_suggestion(ticket: dict, title: str) -> dict:
    from maestro import router

    try:
        hint = router.suggest(title)
    except Exception as exc:  # routing table problems should not block ticket creation
        _err(f"router unavailable ({exc}); ticket created without engine suggestion")
        return ticket
    for key in ("engine", "reviewer"):
        if hint.get(key) and not ticket.get(key):
            ticket[key] = hint[key]
    return ticket


def _home_or_err():
    """ensure_home() or None after printing a clear error (fail closed, no traceback)."""
    from maestro import home as home_mod

    try:
        return home_mod.ensure_home()
    except (OSError, ValueError) as exc:
        _err(f"cannot use MAESTRO_HOME: {exc}")
        return None


def cmd_init(args) -> int:
    from maestro import home as home_mod
    from maestro import tickets

    home = _home_or_err()
    if home is None:
        return 2
    try:
        raw = home_mod.read_config_raw(home)
    except ValueError as exc:
        _err(f"existing config.json is not usable ({exc}); fix it or move it away, init will not overwrite it")
        return 2
    cfg = home_mod.config(home)
    if raw is None or (args.demo and "demo" not in cfg["adapters"]):
        merged = dict(raw or {})
        merged.update(cfg)
        if args.demo and "demo" not in merged["adapters"]:
            merged["adapters"] = list(merged["adapters"]) + ["demo"]
        try:
            home_mod.write_config(home, merged)
        except (OSError, ValueError) as exc:
            _err(f"cannot write config.json: {exc}")
            return 2
    created = 0
    if args.demo:
        from maestro import router

        existing, _ = tickets.load_all(home)
        titles = {t.get("title") for t in existing}
        for spec in DEMO_TICKETS:
            if spec["title"] in titles:
                continue
            kind = None
            try:
                kind = router.suggest(spec["title"]).get("kind")
            except Exception:
                pass
            t = tickets.new(spec["title"], spec["project"], kind)
            t = _apply_suggestion(t, spec["title"])
            for key, value in spec.items():
                if key not in ("title", "project"):
                    t[key] = value
            tickets.save(home, t)
            created += 1
    print(f"MAESTRO_HOME ready at {home}")
    if args.demo:
        print(f"demo adapter enabled, {created} synthetic ticket(s) created")
    return 0


def cmd_new(args) -> int:
    from maestro import router
    from maestro import tickets

    home = _home_or_err()
    if home is None:
        return 2
    kind = None
    try:
        kind = router.suggest(args.title).get("kind")
    except Exception as exc:
        _err(f"router unavailable ({exc})")
    try:
        t = tickets.new(args.title, args.project, kind)
        t = _apply_suggestion(t, args.title)
        tickets.save(home, t)
    except ValueError as exc:
        _err(f"invalid ticket: {exc}")
        return 2
    print(t["id"])
    return 0


def cmd_list(args) -> int:
    from maestro import board
    from maestro import home as home_mod
    from maestro import tickets

    home = home_mod.home_dir()
    if not home.exists() and not home.is_symlink():
        _err(f"{home} does not exist, run `python -m maestro init` first")
        return 1
    try:
        home_mod.verify_private_dir(home)
    except ValueError as exc:
        _err(f"cannot use MAESTRO_HOME: {exc}")
        return 2
    items, problems = tickets.load_all(home)
    for t in items:
        t["effective_status"] = board.effective_status(t)
    if args.json:
        print(json.dumps({"tickets": items, "problems": problems}, indent=2))
        return 0
    if not items:
        print("no tickets")
    order = {status: i for i, status in enumerate(board.COLUMNS)}
    for t in sorted(items, key=lambda x: (order.get(x["effective_status"], 99), str(x.get("id", "")))):
        engine = t.get("built_by") or t.get("engine") or "-"
        print(f"{t.get('id', '?'):<40} {t['effective_status']:<10} {engine:<12} {t.get('title', '')}")
    for p in problems:
        _err(f"problem: {p}")
    return 0


def _find(items: list, ticket_id: str):
    for t in items:
        if t.get("id") == ticket_id:
            return t
    return None


@contextlib.contextmanager
def _move_lock(home):
    """One review move at a time, so two of them cannot overwrite each other."""
    fd = os.open(os.path.join(str(home), ".move.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def cmd_move(args) -> int:
    home = _home_or_err()
    if home is None:
        return 2
    try:
        with _move_lock(home):
            return _move(args, home)
    except OSError as exc:
        _err(f"cannot lock the ticket store ({exc.__class__.__name__})")
        return 2


def _move(args, home) -> int:
    from maestro import review
    from maestro import tickets

    items, _ = tickets.load_all(home)
    t = _find(items, args.id)
    if t is None:
        _err(f"ticket not found: {args.id}")
        return 1
    sha = ""
    if args.sha is not None:
        sha = args.sha.strip().lower()
        if not SHA_ARG_RE.fullmatch(sha):
            _err("--sha must be 4 to 64 hexadecimal characters")
            return 2
    by = (args.by or "").strip()
    try:
        new_status = review.next_status(t.get("status"), args.event)
    except ValueError as exc:
        _err(str(exc))
        return 2
    event = args.event
    if event == "start":
        builder = by or t.get("built_by") or t.get("engine")
        if not builder:
            _err("start needs --by ENGINE (this ticket has no suggested engine)")
            return 2
        t["built_by"] = builder
    elif event == "request_review":
        if not sha:
            _err("request_review needs --sha SHA (the commit to review)")
            return 2
        if sha != t.get("sha"):
            t["reviewed_by"] = ""
            t["reviewed_sha"] = ""
        t["sha"] = sha
    elif event == "approve":
        if not by:
            _err("approve needs --by ENGINE (the reviewer)")
            return 2
        current = t.get("sha") or ""
        if not sha:
            _err("approve needs --sha SHA (the commit the reviewer actually read)")
            return 2
        if sha != current:
            _err(f"--sha {sha} is not the commit under review ({current}); run request_review --sha {sha} first")
            return 2
        candidate = dict(t, reviewed_by=by, reviewed_sha=sha)
        ok, reason = review.review_ok(candidate)
        if not ok:
            _err(f"approve refused: {reason}")
            return 2
        t["reviewed_by"] = by
        t["reviewed_sha"] = sha
    elif event == "merge":
        if sha and sha != t.get("sha"):
            _err(f"merge refused: --sha {sha} is not the reviewed commit ({t.get('sha')})")
            return 2
        ok, reason = review.review_ok(t)
        if not ok:
            _err(f"merge refused: {reason}")
            return 2
    elif event in ("request_changes", "reopen"):
        t["reviewed_by"] = ""
        t["reviewed_sha"] = ""
    t["status"] = new_status
    t["updated_at"] = _now()
    try:
        tickets.save(home, t)
    except ValueError as exc:
        _err(f"invalid ticket: {exc}")
        return 2
    print(f"{t['id']}: {new_status}")
    return 0


def cmd_suggest(args) -> int:
    from maestro import router

    print(json.dumps(router.suggest(args.title), indent=2))
    return 0


def cmd_serve(args) -> int:
    from maestro import home as home_mod
    from maestro import server

    home = _home_or_err()
    if home is None:
        return 2
    port = args.port if args.port is not None else int(home_mod.config(home).get("port", 8787))
    if not 1 <= port <= 65535:
        _err(f"invalid port {port}")
        return 2
    try:
        httpd = server.make_server(home, port)
    except (OSError, ValueError) as exc:
        _err(f"cannot start server: {exc}")
        return 1
    print(f"AgenticIDE Octopus on http://127.0.0.1:{port}/ (read only, Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def cmd_doctor(args) -> int:
    from maestro import doctor

    return doctor.main(as_json=args.json)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="maestro", description="AgenticIDE Octopus: read only control room for coding agents.")
    p.add_argument("--version", action="version", version=f"agenticide-octopus {VERSION}")
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("init", help="create MAESTRO_HOME")
    s.add_argument("--demo", action="store_true", help="enable the demo adapter and add synthetic tickets")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("new", help="create a ticket")
    s.add_argument("title")
    s.add_argument("--project", default="default")
    s.set_defaults(func=cmd_new)

    s = sub.add_parser("list", help="list tickets")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("move", help="apply a review event to a ticket")
    s.add_argument("id")
    s.add_argument("event", choices=EVENTS)
    s.add_argument("--by", help="engine that built (start, defaults to the suggested engine) or reviewed (approve, required)")
    s.add_argument("--sha", help="commit sha under review (required for request_review)")
    s.set_defaults(func=cmd_move)

    s = sub.add_parser("suggest", help="suggest builder and reviewer for a title")
    s.add_argument("title")
    s.set_defaults(func=cmd_suggest)

    s = sub.add_parser("serve", help="serve the board on 127.0.0.1")
    s.add_argument("--port", type=int)
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("doctor", help="check the installation")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_doctor)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
