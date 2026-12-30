# Configure the Claude Code adapter

The `claude_code` adapter lists your Claude Code sessions so they show up in the session list. It is **off by
default** and only reads; it never starts, resumes, stops or messages a session.

## How it works

When enabled, the adapter runs exactly this fixed argument list, without a shell:

```
claude agents --json --all
```

It parses the JSON output (with a size limit) and keeps only these fields for each session:

| Field | Meaning |
|---|---|
| `id` | Session identifier as reported by the CLI |
| `engine` | Always `claude_code` (the review gate maps it to the same family as `claude`) |
| `name` | Session `name` or `title` as reported by the CLI, else the id. Descriptions and summaries are never kept |
| `state` | One of `working`, `waiting`, `idle`, `stopped`, `unknown` |
| `cwd_name` | Basename of the working directory only, never the full path |
| `updated_at` | Last activity timestamp as reported (falls back to `startedAt`), or `null` |

Message content is never read. Error messages from the adapter never include file system paths.

## Enable it

1. Make sure the `claude` command is on your `PATH` and that `claude agents --json --all` works in your terminal.
2. Add the adapter to `MAESTRO_HOME/config.json`:

   ```json
   {"adapters": ["claude_code"], "port": 8787}
   ```

3. Check it:

   ```sh
   python3 -m maestro doctor
   ```

4. Start the board with `python3 -m maestro serve` and open the session list.

## Troubleshooting

- **"claude not found"**: install Claude Code or fix your `PATH`, then run `doctor` again.
- **The command fails or prints something unexpected**: the session list shows a problem line for the adapter and
  the rest of the board keeps working. Your CLI version may not support `agents --json --all`; update it.
- **Some sessions show `unknown`**: the CLI reported a state the adapter does not map. That is expected and harmless.

## Disable it

Remove `"claude_code"` from the `adapters` list. Nothing else is stored.
