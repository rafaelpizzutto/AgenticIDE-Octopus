# Agent Maestro (working name): v0.1 specification

A local, read-only control room for coding agents: a Kanban board and a session list in the browser, plus a
deterministic "maestro" that suggests which engine builds and which one reviews. Inspired by the ideas of
Orca (run/task/dispatch contract) and Hermes Agent (review states). No code is copied from either.

## Hard rules
- Python 3.11+, standard library ONLY. No third party packages, no build step, no CDN. Vanilla HTML, CSS, JS.
- v0.1 EXECUTES NO AGENT WORK. No route merges, sends or deploys. HTTP is GET/HEAD only.
  The only subprocesses are fixed argument lists in session adapters that LIST sessions, and they are off by default.
  The server runs them through a cache (at most one run in flight, refreshed at most every 10 s), never per request,
  and /api/board never runs them. Cross site requests (foreign Origin, Sec-Fetch-Site other than same-origin/none) get 403.
- Server binds 127.0.0.1 only. Refuses other binds. Checks the Host header (DNS rebinding). Strict CSP
  (default-src 'self'), X-Content-Type-Options, no CORS. All data is rendered with textContent, never innerHTML.
- State lives outside the code, in MAESTRO_HOME (default ~/.local/share/agent-maestro), created 0700. An existing
  directory must be a real directory owned by the user with mode 0700, or commands refuse to use it.
- Everything that reads files treats content as untrusted: size limits, no symlink following, no path traversal.
- Only synthetic data. No real names, hosts, domains, IDs, e-mails, paths of any real person or company.
- Never use the em dash or en dash characters anywhere (code, comments, docs, UI, tests).
- Documentation in English, plus README.pt-BR.md. License Apache-2.0.

## Layout and ownership (each builder writes ONLY its own files)
- core:     maestro/__init__.py (VERSION="0.1.0"), maestro/home.py, maestro/tickets.py, maestro/board.py, tests/test_core.py
- adapters: maestro/adapters/__init__.py, demo.py, claude_code.py, codex.py, maestro/sessions.py, tests/test_adapters.py
- web:      maestro/server.py, maestro/web/{index.html,app.js,style.css}, tests/test_server.py
- router:   maestro/router.py, maestro/review.py, maestro/data/routing.json, tests/test_router.py
- cli:      maestro/__main__.py, maestro/cli.py, maestro/doctor.py, install.sh, pyproject.toml, tests/test_cli.py
- docs:     README.md, README.pt-BR.md, LICENSE, SECURITY.md, CONTRIBUTING.md, docs/*.md, .gitignore, .github/workflows/ci.yml

## Interfaces
Ticket (JSON file MAESTRO_HOME/tickets/<id>.json; id matches ^[a-z0-9-]{1,64}$):
  id, title, project, kind, status, engine, reviewer, built_by, reviewed_by, sha, reviewed_sha,
  depends_on (list), created_at, updated_at (ISO 8601 UTC), note
  status in: requested, running, needs_you, in_review, ready, done

maestro.home:    home_dir() -> Path (honors MAESTRO_HOME), ensure_home() -> Path, config() -> dict
                 (MAESTRO_HOME/config.json, {"adapters": [], "port": 8787}; missing or broken file gives defaults)
maestro.tickets: load_all(home) -> (list[dict], list[str] problems); save(home, ticket) -> Path (atomic, validates);
                 new(title, project, kind) -> dict
maestro.board:   COLUMNS (the six statuses, in order); build(tickets, sessions) ->
                 {"columns": {status: [card]}, "problems": [str], "generated_at": iso}
                 A card is the ticket plus "blocked_by" (unfinished depends_on) and "review_ok" (bool, from maestro.review).
                 Column "ready" requires review_ok; otherwise the card is shown in "in_review". Each card also carries
                 "review_reason" and "column" (the column it is shown in).
maestro.review:  review_ok(ticket) -> (bool, reason). True only if reviewed_by is set, differs from built_by,
                 is from another model family, and reviewed_sha == sha (non empty).
                 next_status(current, event) -> str; events: start, ask, request_review, request_changes, approve, merge, reopen.
                 Invalid transitions raise ValueError.
maestro.router:  suggest(title, kind=None) -> {"kind", "engine", "reviewer", "reason"} from data/routing.json by
                 regex rules. No LLM call. Unmatched falls back to routine code. User override file
                 MAESTRO_HOME/routing.json replaces the table.
maestro.sessions: list_sessions(config) -> (list[session], list[str] problems). Session: id, engine, name, state
                 (working, waiting, idle, stopped, unknown), cwd_name (basename only), updated_at or None.
adapters:        each module exposes NAME and list_sessions() -> list[session], raising on failure. Enabled only if
                 NAME is in config["adapters"]. demo (synthetic), claude_code (`claude agents --json --all`),
                 codex (best effort read of ~/.codex/sessions file names and mtimes only, never message content).
maestro.server:  make_server(home, port) -> ThreadingHTTPServer. GET /, /app.js, /style.css, /api/board,
                 /api/sessions, /api/version. Everything else 404; other methods 405.
CLI (python -m maestro): init [--demo], new TITLE [--project P], list, move ID EVENT [--by ENGINE] [--sha SHA],
                 suggest TITLE, serve [--port N], doctor [--json], --version.

## Done
`python3 -m unittest discover -s tests` passes, `python3 -m maestro init --demo && python3 -m maestro serve`
shows a board with synthetic data on a clean MAESTRO_HOME.
