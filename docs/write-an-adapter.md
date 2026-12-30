# Write a session adapter

An adapter teaches AgenticIDE Octopus how to **list** the sessions of one agent engine. Adapters never act on sessions.

## The contract

An adapter is a module in `maestro/adapters/` that exposes two things:

```python
NAME = "myengine"            # the name users put in config["adapters"]

def list_sessions() -> list[dict]:
    """Return the current sessions. Raise on failure."""
```

Each session is a dict with exactly these keys:

| Key | Type | Rules |
|---|---|---|
| `id` | str | Stable identifier, short, no newlines |
| `engine` | str | Your engine name, usually equal to `NAME` |
| `name` | str | Human friendly name, may be empty |
| `state` | str | One of `working`, `waiting`, `idle`, `stopped`, `unknown` |
| `cwd_name` | str | **Basename only** of the working directory, never a full path; may be empty |
| `updated_at` | str or None | ISO 8601 UTC, or `None` if unknown |

`maestro.sessions.list_sessions(config)` calls every enabled adapter, collects their sessions and turns any
exception into a problem string. So: **raise on failure**, do not print, do not return partial garbage.

An adapter is used only if its `NAME` appears in `config["adapters"]`. New adapters must stay off by default.

## Rules

1. **Read only.** List sessions; never start, resume, stop, send to or modify one.
2. **Fixed argument lists.** If you call a CLI, use `subprocess.run([...], shell=False, timeout=..., capture_output=True)`
   with a constant list. Never build arguments from file contents, config values or user input.
3. **Bounded input.** Cap the bytes you read and the number of entries you scan. Do not follow symlinks.
4. **Metadata only.** Never read message content, prompts or tool output. Keep only the fields above.
5. **Privacy.** Reduce paths to their basename. Drop anything that looks like a token, e-mail or hostname.
6. **Standard library only.**
7. **Map states conservatively.** If you are not sure, use `unknown`.

## Example

```python
"""Adapter for a hypothetical "toyagent" CLI."""
import json
import os
import subprocess

NAME = "toyagent"
_MAX_BYTES = 1_000_000
_STATES = {"busy": "working", "asking": "waiting", "idle": "idle", "exited": "stopped"}


def list_sessions():
    proc = subprocess.run(
        ["toyagent", "ps", "--json"],
        shell=False,
        capture_output=True,
        timeout=5,
        check=True,
    )
    if len(proc.stdout) > _MAX_BYTES:
        raise ValueError("toyagent output too large")
    sessions = []
    for item in json.loads(proc.stdout):
        sessions.append({
            "id": str(item.get("id", ""))[:128],
            "engine": NAME,
            "name": str(item.get("title", ""))[:200],
            "state": _STATES.get(item.get("status"), "unknown"),
            "cwd_name": os.path.basename(str(item.get("cwd", "")).rstrip("/")),
            "updated_at": item.get("updated_at") or None,
        })
    return sessions
```

## Testing

Add tests in `tests/test_adapters.py` that **do not need the real CLI**: patch `subprocess.run` or point the adapter at
a temporary directory with synthetic files. Cover at least:

- normal output maps to the right states;
- broken JSON, oversized output, timeouts and a missing binary raise;
- full paths are reduced to basenames;
- the adapter is ignored when its name is not in `config["adapters"]`.

Then document it in `docs/configure-<engine>.md` following the Claude and Codex guides.
