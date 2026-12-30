# AgenticIDE Octopus

A local, read-only control room for your coding agents.

AgenticIDE Octopus gives you one browser tab with two things:

- a **Kanban board** of the work you asked your agents to do (requested, running, needs you, in review, ready, done);
- a **session list** that shows which agent sessions exist on your machine and what state they are in.

On top of that, a small deterministic **maestro** suggests which engine should build a ticket and which one should
review it, and refuses to call a ticket "ready" until a reviewer from a different model family has approved the
exact commit that was built.

> Português: veja [README.pt-BR.md](README.pt-BR.md).

## Why

If you run more than one coding agent (Claude Code, Codex, others), the real questions during the day are simple:
what is running, what is waiting for me, what was reviewed and by whom. AgenticIDE Octopus answers them from local files
and local commands, without sending anything anywhere and without touching your repositories.

## What v0.1 is, and what it is not

| v0.1 does | v0.1 does not |
|---|---|
| Show a board from JSON ticket files | Run, resume or stop any agent |
| List sessions through opt-in adapters | Merge, push, deploy or send messages |
| Suggest builder and reviewer by regex rules | Call any LLM or remote API |
| Enforce cross review before "ready" | Accept POST, PUT, DELETE or any write over HTTP |
| Bind to 127.0.0.1 only | Listen on your network |

Everything that would execute work (Kanban actions, orchestration) is on the [roadmap](docs/roadmap.md) and is
gated behind a separate approver daemon with device signatures. It is not in this release.

## Requirements

- Python 3.11 or newer.
- Nothing else. Standard library only, no build step, no CDN, no npm.

## Quickstart

```sh
# from your clone of this repository (replace the URL with wherever you got it)
cd agenticide-octopus

# Create a state directory with synthetic demo data
python3 -m maestro init --demo

# Open the board
python3 -m maestro serve
# then visit http://127.0.0.1:8787/
```

To try it without touching your real state directory:

```sh
MAESTRO_HOME="$(mktemp -d)" python3 -m maestro init --demo
```

An optional `./install.sh` helper is included. Read it before running it. It writes a launcher that runs Python in
isolated mode (`-I`), so modules in the directory you run it from are never imported. `./install.sh --venv` uses
pip, which downloads the setuptools build backend from PyPI; the default launcher mode downloads nothing.

## Everyday use

```sh
python3 -m maestro new "Fix rounding in invoice totals" --project demo-shop
python3 -m maestro list                      # shows the new ticket id
python3 -m maestro suggest "Fix rounding in invoice totals"   # critical: codex builds, claude reviews
python3 -m maestro move <id> start --by codex
python3 -m maestro move <id> request_review --sha 1a2b3c4
python3 -m maestro move <id> approve --by claude --sha 1a2b3c4
python3 -m maestro move <id> merge
python3 -m maestro doctor
```

The router only *suggests* an engine and a reviewer (`engine`, `reviewer` on the ticket). What actually happened is
recorded by the moves (`built_by`, `reviewed_by`), and the board shows the recorded names when they exist and labels
the suggestion as "suggested" otherwise. `start` without `--by` records the suggested engine as the builder.

| Command | What it does |
|---|---|
| `init [--demo]` | Creates `MAESTRO_HOME` (mode 0700). `--demo` adds synthetic tickets and demo sessions. |
| `new TITLE [--project P]` | Creates a ticket in `requested`. |
| `list [--json]` | Prints your tickets and the column the board shows them in (`--json` for machine output). |
| `move ID EVENT [--by ENGINE] [--sha SHA]` | Applies a review event to a ticket. `request_review` needs `--sha`, `approve` needs `--by` and `--sha`. |
| `suggest TITLE` | Prints the suggested kind, builder, reviewer and the reason. |
| `serve [--port N]` | Starts the read-only web UI on 127.0.0.1. |
| `doctor [--json]` | Checks Python version, home permissions, config and adapters. |
| `--version` | Prints the version. |

### Review states

Events: `start`, `ask`, `request_review`, `request_changes`, `approve`, `merge`, `reopen`. Invalid transitions are
rejected. A card only appears in **ready** when all of these are true:

1. `reviewed_by` is set and differs from `built_by`;
2. the reviewer is from another model family than the builder;
3. `reviewed_sha` equals `sha`, and neither is empty.

Otherwise the card stays in **in review**, with the reason shown on the card. The CLI enforces the same gate:
`approve` needs the `--sha` the reviewer read and is refused when the reviewer would not pass these checks, `merge` is refused unless the current review is
valid, and `request_changes`, `reopen` or a new `--sha` clear the previous review.

The check is declarative, an honor system: AgenticIDE Octopus trusts the engine names you type. Model families are
detected from the name prefix (`claude`, `codex`, `gpt`, `gemini` and others); an unknown name counts as its own
family, so `--by tests` or `--by me` passes as "another family". It keeps an agent from silently approving its own
work, it does not prove who reviewed.

### Routing suggestions

`maestro suggest` matches the title against regex rules in `maestro/data/routing.json`. Example defaults:

| Kind | Builds | Reviews |
|---|---|---|
| `critical`: money, security, auth, access policies, migrations | codex | claude |
| `geometry`: geometry, 3D, numeric computation | claude | codex |
| `planning`: planning and architecture | claude | codex |
| `docs`: documentation and copy | claude | codex |
| `routine`: everything else (fallback) | claude | tests |

Put your own table in `$MAESTRO_HOME/routing.json` and it replaces the default entirely. No LLM is ever called to
route.

## Configuration

State lives outside the code, in `MAESTRO_HOME` (default `~/.local/share/agenticide-octopus`):

```
MAESTRO_HOME/
  config.json      {"adapters": [], "port": 8787}
  routing.json     optional, replaces the default routing table
  tickets/<id>.json
```

Ticket ids match `^[a-z0-9-]{1,64}$`. A missing or broken `config.json` falls back to defaults, and `doctor` tells you.

Session adapters are **off by default**. Enable them by name in `config.json`:

```json
{"adapters": ["claude_code", "codex"], "port": 8787}
```

- [Configure Claude Code](docs/configure-claude.md)
- [Configure Codex](docs/configure-codex.md)
- [Write your own adapter](docs/write-an-adapter.md)

Set `MAESTRO_DEBUG=1` to print one log line per HTTP request to stderr while `serve` runs.

## Security in one paragraph

The server binds 127.0.0.1 and refuses any other address, checks the `Host` header against DNS rebinding, sends a
strict Content Security Policy (`default-src 'self'`) and `X-Content-Type-Options: nosniff`, sets no CORS headers,
answers only GET and HEAD, and renders every value with `textContent`. Ticket and session files are treated as
untrusted input: size limits, no symlink following, no path traversal. Adapters run fixed argument lists, never a
shell, at most once every 10 seconds no matter how many requests arrive. While `serve` runs, any local process or
user on the same machine can read the board through the loopback port. See [SECURITY.md](SECURITY.md) for the full threat model and how to report a vulnerability privately.

## Development

```sh
python3 -m unittest discover -s tests
```

See [CONTRIBUTING.md](CONTRIBUTING.md). The short version: standard library only, tests for every change,
synthetic data only, and no em dash or en dash characters anywhere (CI checks this).

## Credits

The run, task and dispatch vocabulary was inspired by ideas from the Orca project, and the review states by ideas
from Hermes Agent. No code was copied from either.

## License

[Apache License 2.0](LICENSE).
