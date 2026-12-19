# Agents History Vector

[English](README.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

Codex saves sessions in one directory, Claude Code in another. Yesterday’s fix might be on a laptop, in a VM or on a VPS. **Search all those conversations in one local SQLite file** (`data/agent-logs.db`) without remembering which agent or machine you used.

The importer reads new records without modifying the originals. Search by phrase, find related messages with local vectors, then open the surrounding conversation to see whether the fix worked. The model and SSH cache stay outside the database.

```mermaid
flowchart LR
  A["Local folders and backups"] --> C["Incremental import"]
  B["VM or VPS via SSH"] --> C
  C --> D[("One SQLite archive<br/>agent-logs.db")]
  D --> E["Text and vector search"]
  E --> F["Web · CLI · HTTP API · MCP"]
```

[Sources and SSH](docs/SOURCES.md) · [Backups and upgrades](docs/OPERATIONS.md) · [API + MCP](docs/API-MCP.md)

![Finding a timeout and checking the follow-up in a demo session](docs/images/search-en.png)

## Why use it?

- **Follow the evidence.** Find a message, read its neighbors and jump to the end of the session. Filter by project, machine, agent or date.
- **Start with text.** Search words and exact substrings without a model. Add local semantic search later to find similar discussions with different wording.
- **Reuse one index.** The CLI and read-only MCP adapter query SQLite even when the web server is offline. Optional SSH sources bring other machines into the same search.

## Quick start on Windows

Run this command in PowerShell from the project directory with Python 3.11+. It creates a virtual environment, installs dependencies, preserves existing configuration and opens the site. Select EN or RU in the header. The browser remembers the choice.

```powershell
.\install.ps1
```

Use `-NoStart` to review `config.json` first. Choose **Sync → Start sync** to import. Without a local model, the sample configuration skips vectorization. Alternatively, install manually below.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts\requirements.txt
if (-not (Test-Path config.json)) { Copy-Item scripts\config.example.json config.json }
```

In `config.json`, keep only the sources you want to index. Check their paths. SSH is disabled by default.

```powershell
.\.venv\Scripts\python.exe -m scripts index
.\.venv\Scripts\python.exe -m scripts serve
```

Open [the web interface](http://127.0.0.1:8765). Stop with Ctrl+C. Run `index` again after new conversations. Try the following in a second terminal, replacing the query with a phrase from your logs.

```powershell
.\.venv\Scripts\python.exe -m scripts investigate "timeout" --limit 3
.\.venv\Scripts\python.exe -m scripts health
```

If the last JSONL record has no trailing newline, the importer waits for the writer to finish it. Run `index` again after the newline is written.

## Optional semantic search

The first command downloads the multilingual model. Repeat the timed indexing step to cover more messages. Text search remains available during indexing.

```powershell
.\.venv\Scripts\python.exe scripts\prepare_model.py
.\.venv\Scripts\python.exe -m scripts vectors --max-seconds 240
```

## One archive across machines

Each agent can have multiple entries in `agents.<agent>.sources`. Combine local folders, mounted backups, another PC, a VPS and virtual machines. The example below belongs in `agents.codex.sources`. Use unique source IDs and a stable `machine` label for each host.

```json
[
  {"id":"desktop","type":"local","machine":"local","paths":["~/.codex/sessions","~/.codex/archived_sessions"]},
  {"id":"vps-codex","type":"ssh","machine":"vps","host":"my-vps","shell":"posix","python":"python3","paths":["~/.codex/sessions"]},
  {"id":"vm-codex","type":"ssh","machine":"dev-vm","host":"my-vm","shell":"cmd","python":"python","paths":["~/.codex/sessions"]}
]
```

For SSH, install Python on the remote host and configure key-based, noninteractive access from the indexing account. Replace the example aliases. Windows guests can use `shell: "cmd"` and `python: "python"`. Optional `virtualbox_vm` checks a local VirtualBox guest before syncing. Keep SSH private keys outside the project. Remote logs are copied locally.

## Automatic indexing and web startup on Windows

Open **Sync → Indexing schedule**. Choose the hours and apply the schedule. The default is **03:00–07:00 UTC**. Local time uses the server clock. A single daily run imports changes and builds vectors until the queue is empty or the window ends. The Windows user must be logged in. Use Disable to remove the task.

![Schedule settings with demo data](docs/images/sync-en.png)

```json
{"schedule_window":{"timezone":"UTC","start_hour":3,"end_hour":7}}
```

CLI alternative after editing `config.json` (`timezone` accepts `UTC` or `local`). Run `install` again to apply changes. Website startup at sign-in is independent and optional.

```powershell
.\.venv\Scripts\python.exe -m scripts schedule install
.\.venv\Scripts\python.exe -m scripts schedule status
# .\.venv\Scripts\python.exe -m scripts schedule remove

.\scripts\autostart.ps1 install
.\scripts\autostart.ps1 status
# .\scripts\autostart.ps1 remove
```

## Privacy

The local HTTP API has no API key. Keep it on loopback. Treat the database, logs and exports as private. Automatic masking can miss secrets. An MCP client can pass retrieved text to its model provider.

[API + MCP](docs/API-MCP.md) · [config.example.json](scripts/config.example.json) · [MIT License](LICENSE)
