# 0001: Local server, SQLite and a file inbox

Status: accepted.

## Context

The board must run on one Mac without installs. Scheduled refreshes run in a workspace that cannot reach the Mac's `localhost`, but can share a folder.

## Decision

- A Python standard-library server on `127.0.0.1` serves a plain-JavaScript page and a JSON API.
- SQLite is the only source of truth. `foresight-data.json` is a copy for refreshes to read, never read back by the server.
- Refreshes hand over updates as files in `inbox/`. Only the server writes to the database.
- The Host header is checked on every request; writes also need a matching Origin and a per-start token.

## Consequences

- A program must be running for the board to open, so it can start at login.
- One writer means the merge rules and the protection of your edits live in one place.
- No framework: routing, validation and security headers are ours to write and test.
- The handoff depends on the scheduled task having access to this folder.
