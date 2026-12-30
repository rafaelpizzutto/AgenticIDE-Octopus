"""Deterministic router: suggests which engine builds and which reviews.

No LLM call. A title is matched against ordered regex rules from
maestro/data/routing.json; the first match decides the kind. If the user has
MAESTRO_HOME/routing.json, that file replaces the built in table entirely.
A broken or unsafe override is ignored and the built in table is used.
"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

BUILTIN_TABLE = Path(__file__).resolve().parent / "data" / "routing.json"
MAX_TABLE_BYTES = 64 * 1024
MAX_TITLE_CHARS = 500
MAX_RULES = 500
MAX_PATTERN_CHARS = 1000


def verify_private_dir(path):
    from maestro import home

    home.verify_private_dir(path)


def _home_dir() -> Path:
    try:
        from maestro.home import home_dir  # type: ignore

        return Path(home_dir())
    except Exception:
        env = os.environ.get("MAESTRO_HOME")
        if env:
            return Path(env).expanduser()
        return Path.home() / ".local" / "share" / "agenticide-octopus"


def _read_json(path: Path) -> dict:
    """Read a small JSON object without following symlinks. Raises ValueError."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise ValueError(f"cannot stat {path.name}: {exc}") from None
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"{path.name} is a symlink, refused")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"{path.name} is not a regular file")
    if st.st_size > MAX_TABLE_BYTES:
        raise ValueError(f"{path.name} is larger than {MAX_TABLE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ValueError(f"cannot open {path.name}: {exc}") from None
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(MAX_TABLE_BYTES + 1)
    if len(raw) > MAX_TABLE_BYTES:
        raise ValueError(f"{path.name} is larger than {MAX_TABLE_BYTES} bytes")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path.name} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def validate_table(data: dict) -> tuple[dict, list[str]]:
    """Normalize a routing table. Returns (table, problems). Raises ValueError
    if the table is unusable (no kinds, or no usable fallback kind)."""
    problems: list[str] = []
    kinds_in = data.get("kinds")
    if not isinstance(kinds_in, dict) or not kinds_in:
        raise ValueError("table has no 'kinds' object")
    kinds: dict[str, dict] = {}
    for name, spec in kinds_in.items():
        if not isinstance(name, str) or not isinstance(spec, dict):
            problems.append(f"kind {name!r} ignored: not an object")
            continue
        engine, reviewer = spec.get("engine"), spec.get("reviewer")
        if not (isinstance(engine, str) and engine.strip() and isinstance(reviewer, str) and reviewer.strip()):
            problems.append(f"kind {name!r} ignored: needs engine and reviewer")
            continue
        label = spec.get("label") if isinstance(spec.get("label"), str) else name
        kinds[name] = {"engine": engine.strip(), "reviewer": reviewer.strip(), "label": label}
    fallback = data.get("fallback", "routine")
    if not isinstance(fallback, str) or fallback not in kinds:
        raise ValueError(f"fallback kind {fallback!r} is not defined")
    rules: list[tuple[re.Pattern[str], str, str]] = []
    rules_in = data.get("rules", [])
    if not isinstance(rules_in, list):
        problems.append("'rules' is not a list, no rules loaded")
        rules_in = []
    for i, rule in enumerate(rules_in[:MAX_RULES]):
        if not isinstance(rule, dict):
            problems.append(f"rule {i} ignored: not an object")
            continue
        pattern, kind = rule.get("pattern"), rule.get("kind")
        if kind not in kinds:
            problems.append(f"rule {i} ignored: unknown kind {kind!r}")
            continue
        if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_PATTERN_CHARS:
            problems.append(f"rule {i} ignored: bad pattern")
            continue
        try:
            compiled = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            problems.append(f"rule {i} ignored: invalid regex ({exc})")
            continue
        rules.append((compiled, kind, pattern))
    if len(rules_in) > MAX_RULES:
        problems.append(f"only the first {MAX_RULES} rules were loaded")
    return {"kinds": kinds, "fallback": fallback, "rules": rules}, problems


def load_table(home: Path | str | None = None) -> tuple[dict, str, list[str]]:
    """Return (table, source, problems). source is "user" or "builtin"."""
    problems: list[str] = []
    base = Path(home) if home is not None else _home_dir()
    override = base / "routing.json"
    try:
        if os.path.lexists(base):
            # Rules from a folder other users can reach are never read.
            verify_private_dir(base)
        table, extra = validate_table(_read_json(override))
        return table, "user", extra
    except FileNotFoundError:
        pass
    except ValueError as exc:
        problems.append(f"user routing.json ignored: {exc}")
    table, extra = validate_table(_read_json(BUILTIN_TABLE))
    return table, "builtin", problems + extra


def suggest(title: str, kind: str | None = None, home: Path | str | None = None) -> dict:
    """Suggest {"kind", "engine", "reviewer", "reason"} for a ticket title."""
    table, source, problems = load_table(home)
    kinds = table["kinds"]
    text = (title if isinstance(title, str) else "")[:MAX_TITLE_CHARS]
    note = f" ({source} table)"
    if problems:
        note += "; " + "; ".join(problems)

    if kind is not None:
        if kind in kinds:
            chosen, reason = kind, f"kind {kind!r} given explicitly"
        else:
            chosen = table["fallback"]
            reason = f"kind {kind!r} is not in the table, fell back to {chosen!r}"
    else:
        chosen, reason = "", ""
        for compiled, rule_kind, pattern in table["rules"]:
            match = compiled.search(text)
            if match:
                chosen = rule_kind
                reason = f"title matched {match.group(0)!r} (rule for {rule_kind!r})"
                break
        if not chosen:
            chosen = table["fallback"]
            reason = f"no rule matched, fell back to {chosen!r}"

    spec = kinds[chosen]
    return {
        "kind": chosen,
        "engine": spec["engine"],
        "reviewer": spec["reviewer"],
        "reason": reason + note,
    }
