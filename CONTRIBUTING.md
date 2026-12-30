# Contributing

Thanks for helping. AgenticIDE Octopus stays small on purpose, so the rules are strict and short.

## Ground rules

1. **Standard library only.** Python 3.11+, vanilla HTML, CSS and JavaScript. No packages, no build step, no CDN.
2. **Read-only in v0.1.** No change may add a route or command that runs agent work, merges, pushes, sends or
   deploys. HTTP stays GET and HEAD. Execution belongs to the future approver daemon (see
   [docs/roadmap.md](docs/roadmap.md)).
3. **Untrusted input everywhere.** Anything read from disk or from an adapter command has size limits, does not
   follow symlinks and never builds a path from user data without validation.
4. **textContent, never innerHTML.** In the web UI, no inline scripts or styles; the CSP must stay `default-src 'self'`.
5. **Synthetic data only.** Tests, fixtures, screenshots and examples must not contain real names, hosts, domains,
   ids, e-mails or paths of any real person or company. Use things like `demo-shop` and `alice@example.com`.
6. **No em dash or en dash characters**, anywhere. Use a period, comma or colon. CI rejects them.
7. **Every change has tests.** Run them before opening a pull request:

   ```sh
   python3 -m unittest discover -s tests
   ```

## Workflow

1. Open an issue first for anything bigger than a small fix, so we can agree on the shape.
2. Fork, create a branch, keep the pull request focused on one thing.
3. Describe what changed and how you tested it. Screenshots must use the demo data.
4. A maintainer reviews. Changes to `server.py`, adapters or anything security related need a second reviewer.

## Layout

| Path | What lives there |
|---|---|
| `maestro/home.py`, `tickets.py`, `board.py` | State directory, ticket files, board building |
| `maestro/review.py`, `router.py`, `data/routing.json` | Review state machine and routing suggestions |
| `maestro/sessions.py`, `maestro/adapters/` | Session listing and adapters |
| `maestro/server.py`, `maestro/web/` | Read-only HTTP server and UI |
| `maestro/cli.py`, `doctor.py` | Command line |
| `docs/` | Guides and roadmap |

## Adding an adapter

See [docs/write-an-adapter.md](docs/write-an-adapter.md).

## Security issues

Do not open a public issue. Follow [SECURITY.md](SECURITY.md).

## Releases

Publish only through git (tags and GitHub releases). Never zip or tar a working folder: `__pycache__`
files embed the absolute path of your checkout. CI fails when a file in the tree contains a home directory path.

## License

By contributing you agree that your contribution is licensed under the Apache License 2.0.
