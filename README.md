# Agents Memory

[English](README.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

Where did we fix that timeout, and did the fix work? Search your Codex, Claude Code and Zcode conversations together. Open the original exchange and check what the user said after the proposed fix.

```mermaid
flowchart LR
  A["Codex / Claude Code / Zcode"] --> B["Incremental import"]
  B --> C[("SQLite")]
  C --> D["Browser and HTTP API"]
  C --> E["CLI"]
  C --> F["Read-only MCP"]
```

## Why use it?

- **Follow the evidence.** Find a message, read its neighbors and jump to the end of the session. Filter by project, machine, agent or date.
- **Start with text.** Search words and exact substrings without a model. Add local semantic search later to find similar discussions with different wording.
- **Reuse one index.** The CLI and read-only MCP adapter query SQLite even when the web server is offline. Optional SSH sources bring other machines into the same search.

## Quick start on Windows

Use Python 3.11+ and PowerShell from the project root. The interface and CLI help are in Russian.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path config.json)) { Copy-Item config.example.json config.json }
```

In `config.json`, keep only the sources you want to index. Check their paths. SSH is disabled by default.

```powershell
.\.venv\Scripts\python.exe -m agent_logs index
.\.venv\Scripts\python.exe -m agent_logs serve
```

Open [the web interface](http://127.0.0.1:8765). Stop with Ctrl+C. Run `index` again after new conversations. Try the following in a second terminal, replacing the query with a phrase from your logs.

```powershell
.\.venv\Scripts\python.exe -m agent_logs investigate "timeout" --limit 3
.\.venv\Scripts\python.exe -m agent_logs health
```

If the last JSONL record has no trailing newline, the importer waits for the writer to finish it. Run `index` again after the newline is written.

## Optional semantic search

The first command downloads the multilingual model. Repeat the timed indexing step to cover more messages. Text search remains available during indexing.

```powershell
.\.venv\Scripts\python.exe verification\prepare_model.py
.\.venv\Scripts\python.exe -m agent_logs vectors --max-seconds 240
```

## Privacy

The local HTTP API has no API key. Keep it on loopback. Treat the database, logs and exports as private. Automatic masking can miss secrets. An MCP client can pass retrieved text to its model provider.

[API guide in Russian](API.md) · [config.example.json](config.example.json) · [MIT License](LICENSE)
