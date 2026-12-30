# Roadmap

AgenticIDE Octopus v0.1 is a read-only control room. Everything below is **future work**. None of it exists today, and
nothing that executes work will ship until the approver daemon described first is in place.

## Principle: execution only through a separate approver

The web server will never run commands or hold credentials. Any feature that acts (moves real work, starts an agent,
merges, deploys) will go through a **separate approver daemon**:

- it runs as its own process with its own keys, outside the web server;
- it accepts only requests signed by an **enrolled device** (for example a key on your phone or laptop), so a
  browser tab or a script on your machine cannot forge an approval;
- it shows each concrete action (command, repository, commit) to the human and executes only after explicit approval;
- it logs every request, approval and result in an append-only file;
- it can be stopped with a single kill switch file.

Until that daemon exists, reviewed and tested, the items below stay as designs.

## Planned

| Stage | Item | Notes |
|---|---|---|
| Next | **Kanban actions** | Move cards, assign builder and reviewer, request review, from the board. Each action becomes a signed request to the approver, never a direct write from the browser. |
| Next | **Orchestration with cross review** | Dispatch a ticket to the suggested builder, then automatically to a reviewer from another model family, with the review bound to the exact commit SHA. "Ready" keeps requiring `review_ok`. |
| Later | **IDE view** | A read-only panel for editors that shows the board and the sessions for the current project. |
| Later | **Native app** | A small desktop and mobile shell around the same local UI, and the natural home for the device key that signs approvals. |

## Also considered

- More session adapters, contributed by the community (see [write-an-adapter.md](write-an-adapter.md)).
- Ticket import from issue trackers, read only.
- Themes and accessibility improvements in the web UI.

## Not planned

- Remote hosting or multi user accounts. AgenticIDE Octopus is local first.
- Calling an LLM to route work. Routing stays deterministic and auditable.

Ideas and feedback are welcome in issues. Security sensitive design questions go through [SECURITY.md](../SECURITY.md).
