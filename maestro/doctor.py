"""Installation checks for AgenticIDE Octopus. Read only: it never changes files."""

from __future__ import annotations

import json
import sys
from importlib import import_module
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
WEB_FILES = ("index.html", "app.js", "style.css")


def _check(name: str, status: str, detail: str) -> dict:
    return {"name": name, "status": status, "detail": detail}


def check_python() -> dict:
    v = sys.version_info
    ok = (v.major, v.minor) >= (3, 11)
    return _check("python", "ok" if ok else "fail", f"{v.major}.{v.minor}.{v.micro} (needs 3.11+)")


def check_home(home: Path) -> dict:
    from maestro import home as home_mod

    if home.is_symlink():
        return _check("home", "fail", f"{home} is a symlink")
    if not home.exists():
        return _check("home", "warn", f"{home} missing, run `python -m maestro init`")
    if not home.is_dir():
        return _check("home", "fail", f"{home} is not a directory")
    try:
        home_mod.verify_private_dir(home)
    except ValueError as exc:
        if "another user" in str(exc):
            return _check("home", "fail", str(exc))
        return _check("home", "fail", f"{exc} (expected 0o700)")
    if home_mod.path_is_indirect(home):
        return _check("home", "warn", f"{home} (0o700) is reached through a symlinked parent directory")
    return _check("home", "ok", f"{home} (0o700)")


def check_config(home: Path) -> dict:
    """Read config.json exactly like the server does and report every ignored field."""
    from maestro import home as home_mod
    from maestro.sessions import KNOWN_ADAPTERS

    try:
        raw = home_mod.read_config_raw(home)
    except ValueError as exc:
        return _check("config", "fail", f"config.json unusable ({exc}); defaults will be used")
    if raw is None:
        return _check("config", "ok", "no config.json, using defaults")
    effective = home_mod.config(home)
    dropped = []
    if "port" in raw and raw["port"] != effective["port"]:
        dropped.append(f"port {raw['port']!r} ignored (must be an integer 1024 to 65535), using {effective['port']}")
    adapters = raw.get("adapters", [])
    if not isinstance(adapters, list):
        dropped.append("adapters is not a list, no adapter enabled")
    else:
        ignored = [a for a in adapters if a not in effective["adapters"]]
        if ignored:
            dropped.append("invalid adapter names ignored: " + ", ".join(map(repr, ignored)))
    unknown = [a for a in effective["adapters"] if a not in KNOWN_ADAPTERS]
    if dropped:
        return _check("config", "fail", "; ".join(dropped))
    if unknown:
        return _check("config", "warn", f"unknown adapters: {', '.join(unknown)}")
    return _check("config", "ok", f"port {effective['port']}, adapters: {', '.join(effective['adapters']) or 'none'}")


def check_tickets(home: Path) -> dict:
    if not home.exists():
        return _check("tickets", "warn", "no MAESTRO_HOME yet")
    try:
        from maestro import tickets
        items, problems = tickets.load_all(home)
    except Exception as exc:
        return _check("tickets", "fail", f"cannot load tickets ({exc})")
    if problems:
        return _check("tickets", "warn", f"{len(items)} loaded, {len(problems)} problem(s): {problems[0]}")
    return _check("tickets", "ok", f"{len(items)} ticket(s)")


def check_router() -> dict:
    try:
        from maestro import router
        hint = router.suggest("rename a helper function")
    except Exception as exc:
        return _check("router", "fail", f"routing table unusable ({exc})")
    if not isinstance(hint, dict) or not hint.get("engine"):
        return _check("router", "fail", "suggest() returned no engine")
    return _check("router", "ok", f"fallback example ({hint.get('kind')}) goes to {hint.get('engine')}, reviewed by {hint.get('reviewer')}")


def check_sessions(home: Path) -> dict:
    try:
        from maestro import home as home_mod
        from maestro import sessions
        items, problems = sessions.list_sessions(home_mod.config(home))
    except Exception as exc:
        return _check("sessions", "fail", f"session listing failed ({exc})")
    if problems:
        return _check("sessions", "warn", f"{len(items)} session(s), problem: {problems[0]}")
    return _check("sessions", "ok", f"{len(items)} session(s)")


def check_modules() -> dict:
    missing = []
    for mod in ("maestro.home", "maestro.tickets", "maestro.board", "maestro.review",
                "maestro.router", "maestro.sessions", "maestro.server"):
        try:
            import_module(mod)
        except Exception as exc:
            missing.append(f"{mod} ({exc.__class__.__name__})")
    if missing:
        return _check("modules", "fail", "cannot import " + ", ".join(missing))
    return _check("modules", "ok", "all modules import")


def check_web() -> dict:
    web = PKG_DIR / "web"
    missing = [f for f in WEB_FILES if not (web / f).is_file()]
    if missing:
        return _check("web", "fail", "missing " + ", ".join(missing))
    return _check("web", "ok", "static files present")


def run() -> list[dict]:
    checks = [check_python(), check_modules()]
    try:
        from maestro import home as home_mod
        home = home_mod.home_dir()
    except Exception as exc:
        checks.append(_check("home", "fail", f"cannot resolve MAESTRO_HOME ({exc})"))
        return checks + [check_web()]
    home_check = check_home(home)
    if home_check["status"] == "fail":
        # An unsafe home is never read: its config could turn on an adapter.
        return checks + [home_check, check_router(), check_web()]
    checks += [home_check, check_config(home), check_tickets(home),
               check_router(), check_sessions(home), check_web()]
    return checks


def main(as_json: bool = False) -> int:
    checks = run()
    failed = any(c["status"] == "fail" for c in checks)
    if as_json:
        print(json.dumps({"ok": not failed, "checks": checks}, indent=2))
    else:
        for c in checks:
            print(f"[{c['status'].upper():<4}] {c['name']:<9} {c['detail']}")
        print("doctor: " + ("problems found" if failed else "all good"))
    return 1 if failed else 0
