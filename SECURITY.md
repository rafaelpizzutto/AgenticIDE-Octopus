# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately** through GitHub Security Advisories:

1. Open the repository on GitHub and go to the **Security** tab.
2. Choose **Report a vulnerability** (this opens a private advisory draft visible only to maintainers).
3. Describe the issue, the version or commit, and the smallest reproduction you can share.

Do not open a public issue, pull request or discussion for a security problem. Use synthetic data in your report;
never include real tokens, hostnames or personal data.

We aim to acknowledge reports within 7 days and to agree on a disclosure date with you. Credit is given in the
advisory unless you ask otherwise.

## Supported versions

Only the latest release on the `main` branch receives security fixes while the project is in 0.x.

## Threat model

### What AgenticIDE Octopus is

A local, single user, read-only dashboard. It reads ticket JSON files from `MAESTRO_HOME`, optionally lists agent
sessions through opt-in adapters, and serves a web UI on the loopback interface. In v0.1 it executes no agent work.

### Assets

- The contents of your tickets and session metadata (project names, titles, working directory names).
- Your machine: the server must never become a way to run commands, write files or read arbitrary files.
- Your agent sessions: nothing in this tool can start, resume, stop or message them.

### Trust boundaries and adversaries

| Adversary | Example | Mitigation |
|---|---|---|
| A web page open in your browser | Cross site request to `127.0.0.1:8787` | GET/HEAD only, no state changing route, no CORS headers, so other origins cannot read responses |
| DNS rebinding | A hostile domain resolving to 127.0.0.1 | The `Host` header must name the loopback address and the served port; anything else is rejected |
| Another host on your network | Scanning your LAN | Server binds 127.0.0.1 only and refuses any other bind address |
| Hostile content in a ticket or session name | `<script>` in a title | All values rendered with `textContent`, strict CSP `default-src 'self'`, no inline script, `X-Content-Type-Options: nosniff` |
| Hostile or huge files in `MAESTRO_HOME` | Symlink to a secret file, 2 GB JSON, `../` in an id | Size limits, symlinks are not followed, ids must match `^[a-z0-9-]{1,64}$`, broken files are reported as problems and skipped |
| A compromised adapter command output | Unexpected JSON from a CLI | Output is size limited and parsed as data; only whitelisted fields are kept; failure becomes a problem string, not a crash |
| Prompt injection aimed at agents | Text in a ticket telling an agent to do something | v0.1 has no execution path at all; ticket text is never interpreted as instructions |

### Design rules that protect you

- **No execution.** No route merges, pushes, sends or deploys. The only subprocesses are fixed argument lists in
  session adapters that list sessions, never through a shell, and they are off by default. When an adapter is
  enabled, `/api/sessions` serves a cached list that is refreshed at most once every 10 seconds, with a single
  refresh in flight, so no number of requests can start more than one listing command at a time. `/api/board` never
  runs an adapter.
- **Same origin only.** Requests whose `Origin` header names another origin, or whose `Sec-Fetch-Site` is not
  `same-origin` or `none`, are refused with 403 before any work is done.
- **Bounded server.** Connections time out after 10 seconds of inactivity and at most 32 are served at once.
- **Loopback only.** Binding anything other than 127.0.0.1 is refused.
- **Private state.** `MAESTRO_HOME` is created with mode 0700. `doctor` checks the home directory and its permissions.
- **Privacy by default.** Adapters report only the basename of a working directory, never full paths, and adapter
  error messages are reduced to a fixed text or an exception class name. The Claude Code adapter shows the session
  name or title the CLI reports (never descriptions or summaries). The Codex adapter reads session file names and
  modification times only, never message content.
- **State directory checks.** An existing `MAESTRO_HOME` must be a real directory owned by you with mode 0700;
  otherwise every command that uses it refuses to run (nothing is chmodded behind your back).
- **Honor system review.** The cross review gate trusts the engine names typed into `move`; it is a guard against
  an agent approving its own work, not an authentication mechanism.
- **Standard library only.** No third party packages means no dependency supply chain to compromise. The one
  exception is `./install.sh --venv`, where pip downloads the setuptools build backend from PyPI; the default
  launcher mode and `python3 -m maestro` download nothing.
- **Isolated launcher.** The launcher written by `install.sh` runs Python with `-I`, so a `json.py` or `maestro/`
  in the directory you run it from is never imported.
- **Pinned CI.** GitHub Actions are pinned by commit SHA and the workflow token has `contents: read` only.

### Out of scope

- An attacker who already runs code as your user. They can read `MAESTRO_HOME` and your agent files directly.
- Other local users on a shared machine binding the same port first. Run `doctor` and check the URL you open.
- Other local users or processes reading the board. The loopback listener has no authentication: while `serve` is
  running, any account or container that shares the machine's network namespace can read every ticket title, note,
  project and session name through `http://127.0.0.1:<port>/api/board`, even though `MAESTRO_HOME` itself is 0700.
  Do not run `serve` on a shared machine if that matters to you.
- Vulnerabilities in the agent CLIs themselves. Report those to their vendors.

### Future execution features

Anything that executes work (see [docs/roadmap.md](docs/roadmap.md)) will only ship after a separate approver
daemon exists, holding its own keys, accepting only requests signed by an enrolled device and showing each action to
the human before it runs. The web server will never hold execution credentials.
