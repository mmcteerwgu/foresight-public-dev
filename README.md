# Foresight

A personal Kanban board for work goals and projects. It runs only on your Mac, and scheduled Claude tasks can keep it current from Jira, email and meetings.

- Cards in columns you can rename, reorder and color. Each card belongs to a goal or a project.
- Your edits win: a refresh never overwrites a field you have set. The one exception is a ticket closed in Jira, which moves to Done and can be undone.
- The page says when it was last refreshed, and when something failed or is late.
- No accounts, no libraries and no build step. The server answers only to this computer.

## Try it

You need macOS and Python 3.11 or newer.

    ./board/start.command --demo --port 23733    # made-up data, at http://localhost:23733

## Use it

    ./board/start.command                  # start your own board: http://localhost:23732
    ./board/install-autostart.command      # or start it now and at every login
    ./board/uninstall-autostart.command    # stop it, and don't start it at login

Once installed, restart it after changing a `.py` file or `board/config.json`:

    launchctl kickstart -k gui/$(id -u)/local.foresight.board

If the page doesn't open, look in `board/data/server.log`. Only one copy can start at login on a Mac: installing a second one replaces the first.

To fill the board from Jira, email or meetings, see `docs/scheduled-tasks.md`.

## Your data

Your tasks stay in `board/data/`, `foresight-data.json`, `inbox/` and `goals/`. Git ignores all of them. The board makes a daily backup in `board/data/backups/` and keeps the last 14, on the same disk, so back up the folder too.

## Develop

    ./scripts/test.sh    # needs Node and Google Chrome as well

- `board/` server, storage, page and tests
- `foresight-refresh.md`, `foresight-capture.md` what the scheduled runs do
- `docs/adr/` design decisions

## License

MIT. See `LICENSE`.
