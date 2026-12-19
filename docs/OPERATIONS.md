# One codebase, private local state

[English](OPERATIONS.md) · [Русский](OPERATIONS.ru.md) · [Overview](../README.md) · [Sources](SOURCES.md) · [API + MCP](API-MCP.md)

Use one checkout for code, tests and documentation. Run commands from its root. Keep each computer's installation details local.

| Path | Purpose | Git |
| --- | --- | --- |
| `scripts/agents_hub/` | Importers, search, HTTP, MCP and web UI | Tracked |
| `scripts/config.example.json` | Portable example with disabled SSH entries | Tracked |
| `config.json` | Actual paths, hosts, port, time zone and vector settings | Ignored |
| `private/` | Machine-specific helper scripts and notes | Ignored |
| `data/` | SQLite index, model cache, mirrors and runtime logs | Ignored |
| `backups/` | Local database snapshots | Ignored |
| `.venv/`, `.venv-gpu/` | Rebuildable Python environments | Ignored |

Keep SSH keys in the operating system's SSH directory. Ignore rules only affect untracked files. Check `git status --short` and `git diff --cached --stat` before committing. Keep a second private backup on another disk.

## Moving an existing installation

1. Record the current config, port, task names, run account, interpreter and MCP command. Keep the old installation intact for rollback. Pause scheduled writes before the final snapshot.
2. Use the old installation's backup command. For this layout the command is shown below. The destination must be new. SQLite uses WAL, so copying just a live database file may omit recent changes.
3. Run `.\install.ps1 -NoStart` in the new checkout. Review the generated root config. Retain the source IDs and machine labels. Set a separate port for testing. A previous 03:00–07:00 Moscow schedule corresponds to 00:00–04:00 UTC. Choose `local` to follow the server clock instead.
4. Point the new config at an independent copy of the snapshot. Never run two writers against the same database. The index contains imported messages and vectors. It does not contain every source log, model weights, SSH mirror or credential.
5. Check integrity, compare counts, open a known session and verify its follow-up. Prepare the embedding model next to the database before testing semantic search. The supplied preparation script assumes the default `data/` directory.
6. Switch the MCP client to the new interpreter and absolute path to `scripts/mcp_server.py`. Stop the previous site and replace its startup and indexing tasks only after the new copy passes checks. Reinstall tasks when paths change. Roll back by stopping the new tasks and restoring the previous commands and config.

```powershell
.\.venv\Scripts\python.exe -m scripts backup backups\before-upgrade.db
.\.venv\Scripts\python.exe -m scripts check
.\.venv\Scripts\python.exe -m scripts status
.\.venv\Scripts\python.exe -m scripts health
```

## Day-to-day operation

- Start the site with `.\scripts\start.ps1`. Use `-NoBrowser` to keep the browser closed.
- Run a manual refresh with `.\scripts\refresh.ps1`. The time budget is 240 seconds. It bypasses the scheduled window.
- Inspect startup with `.\scripts\autostart.ps1 status` and indexing with `.\.venv\Scripts\python.exe -m scripts schedule status`. These are independent tasks.
- For optional CUDA support, create `.venv-gpu` with `python -m venv .venv-gpu`, then run `.\.venv-gpu\Scripts\python.exe -m pip install -r scripts\requirements-gpu.txt`. Set `vectors.device` to `cuda` only after verifying the runtime. Use that interpreter for CLI commands and task installation too.
- To test code changes, run `.\.venv\Scripts\python.exe -m unittest discover -s tests`. Use synthetic sessions for screenshots.
