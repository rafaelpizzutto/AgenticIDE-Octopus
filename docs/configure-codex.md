# Configure the Codex adapter

The `codex` adapter shows your Codex sessions in the session list. It is **off by default**, best effort, and
strictly read-only.

## How it works

The adapter looks at the Codex sessions directory (`$CODEX_HOME/sessions`, which is `~/.codex/sessions` when
`CODEX_HOME` is not set) and reads **only file names and
modification times**. It never opens a session file, so no prompt, message or tool output is ever read.

From each file name it derives a session `id`; from the modification time it derives `updated_at` and a rough
`state` (recently modified sessions look `working` or `idle`, older ones `stopped`, anything unclear `unknown`).
`engine` is always `codex`. Because file contents are not read, `name` and `cwd_name` may be empty.

Safety limits:

- symlinks are not followed;
- the number of entries scanned is capped (2000 files), and folders are walked newest first so the cap drops the
  oldest sessions;
- nothing outside the sessions directory is touched.

## Enable it

1. Use Codex at least once so the sessions directory exists.
2. Add the adapter to `MAESTRO_HOME/config.json`:

   ```json
   {"adapters": ["codex"], "port": 8787}
   ```

3. Run `python3 -m maestro doctor`, then `python3 -m maestro serve`.

You can enable both adapters at once: `{"adapters": ["claude_code", "codex"]}`.

## Limitations

- "Best effort" means the layout of the sessions directory is not a public contract. If Codex changes it, the
  adapter reports a problem line instead of crashing, and the rest of the board keeps working.
- States are estimates based on time, not on what the session is actually doing.

## Disable it

Remove `"codex"` from the `adapters` list.
