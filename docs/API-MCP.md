# API + MCP · Agents History Vector

[English](API-MCP.md) · [Русский](API-MCP.ru.md) · [Sources](SOURCES.md) · [Operations](OPERATIONS.md)

The browser and HTTP API share a local server. The CLI and read-only MCP adapter access SQLite directly, even when the site is closed. Run the examples from the repository root after [installation](../README.md).

## Connect

The default base URL is `http://127.0.0.1:8765`. Responses are UTF-8 JSON. No API key is required. Keep the listener on loopback. The server checks Host, Origin and cross-site request headers. Send JSON objects with `Content-Type: application/json` for POST requests.

```powershell
$base = 'http://127.0.0.1:8765'
Invoke-RestMethod "$base/api/version"
Invoke-RestMethod "$base/api/help"
```

If the server is offline, run the following in a separate terminal. Stop it with Ctrl+C, or use `.\scripts\start.ps1 -NoBrowser` to run in the background.

```powershell
# From the repository root
.\.venv\Scripts\python.exe -m scripts serve
```

For another computer, forward the port over SSH. Replace the host and username. Keep the same port on both sides for Host validation.

```powershell
ssh -N -L 8765:127.0.0.1:8765 user@index-host
```

## Trace a past decision

1. Check `GET /api/health` for the index version, import age, source states and errors. Messages newer than `last_run.finished_at` may be missing.
2. Start with `GET /api/investigate?q=window%20dragging&limit=5`. The required query is matched against user messages first, then agent replies. Supply `limit` (1–10, default 5), ISO date bounds or the same JSON arrays for `engines`, `machines` and `projects` as in search.
3. Inspect the match, nearby messages and `session_tail` for each session. The last reply may concern another topic. Look for later user feedback before concluding a fix worked.
4. Read the original message and cite its session ID, timestamp and source reference or path. Use the search endpoint for exact commands, filters or paging.

## Search examples

Each request supplies its own filters. Browser selections do not carry over.

```text
http://127.0.0.1:8765/api/search?q=mono&mode=words&since=2026-10-01&sort=date_desc&limit=10
```

### PowerShell

```powershell
$base = 'http://127.0.0.1:8765'
function Get-LogsApi {
    param([string]$Path, [System.Collections.IDictionary]$Params = @{})
    $query = ($Params.GetEnumerator() | ForEach-Object {
        [uri]::EscapeDataString([string]$_.Key) + '=' +
        [uri]::EscapeDataString([string]$_.Value)
    }) -join '&'
    Invoke-RestMethod -Uri ($base + $Path + '?' + $query) -TimeoutSec 60
}

$filters = [ordered]@{
    q = 'mono service'
    mode = 'hybrid'
    engines = ConvertTo-Json -Compress -InputObject @('claude')
    authors = ConvertTo-Json -Compress -InputObject @('user', 'agent')
    categories = ConvertTo-Json -Compress -InputObject @('user', 'assistant')
    since = '2026-09-30T21:00:00.000Z'
    until = '2026-10-15T21:00:00.000Z'
    sort = 'date_desc'
    limit = 10
    offset = 0
}
$result = Get-LogsApi '/api/search' $filters
$result.results | Select-Object id, session_id, timestamp, project, snippet
```

### Python standard library

```python
import json
from urllib.parse import urlencode
from urllib.request import urlopen

BASE = "http://127.0.0.1:8765"

def get(path, **params):
    params = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
              for k, v in params.items()}
    with urlopen(BASE + path + "?" + urlencode(params), timeout=60) as response:
        return json.load(response)

result = get("/api/search", q="mono service", mode="words", engines=["claude"],
             categories=["user", "assistant"], sort="date_desc", limit=10)
for message in result["results"]:
    print(message["id"], message["session_id"], message["snippet"])
```

### curl

```powershell
curl.exe --get 'http://127.0.0.1:8765/api/search' --data-urlencode 'q=mono' --data-urlencode 'mode=words' --data-urlencode 'limit=10'
```

## GET /api/search

Encode arrays and objects as JSON, then URL-encode each parameter. Filters intersect. Missing or null filters impose no restriction. Empty engines, machines, authors or categories arrays match nothing. Empty project and exclusion arrays impose no restriction.

| Parameter | Meaning |
| --- | --- |
| `q` | Up to 1,000 characters. With no query, return the latest matching user request per session, or browse a specified session. |
| `mode` | `words` (default) requires every word as a prefix in any order. Use `substring` for literal code or paths, `semantic` for local vector similarity, or `hybrid` for both text and vectors. |
| `sort` | `date_desc` (default), `date_asc` or `relevance`. |
| `since`, `until` | Inclusive start and exclusive end, ISO 8601. A date alone means midnight UTC. |
| `projects`, `exclude_projects` | Up to 200 exact project paths per array from `/api/status`. These match the message directory, which can differ from the launch directory. |
| `engines`, `machines` | Agent IDs (`codex`, `claude`, `zcode`) and machine labels from status. |
| `authors` | Array of `user` and/or `agent`. Agent includes assistant and tool roles. |
| `categories` | Array of `user`, `assistant`, `reasoning`, `tool`, `turn_end`. Legacy `final` is accepted. |
| `session_id` | Full ID, raw ID or JSONL filename. Use the full ID if ambiguous. |
| `exclude_sessions` | Up to 200 full IDs. Descendant sessions are excluded too. |
| `include_subagents`, `include_internal` | Independent switches. Both default to 0. Use 1 to include descendants or internal sessions. |
| `group_threads` | Set to 1 for one result per session in the current sort order. |
| `collapsed_threads` | Object such as `{"provider:ID":123}` to keep only message 123 in that thread. |
| `limit`, `offset` | Page size 1–100 (default 10) and zero-based offset up to 1,000,000. |
| `last`, `request_id` | Set `last=1` for a full count and the last page. Supply a fresh UUID for cancellation. |
| `project`, `role` | Legacy single project path and role (`user`, `assistant` or `tool`). |

### Response and pagination

```json
{
  "results": [{
    "id": 123,
    "session_id": "claude:UUID",
    "agent": "claude",
    "machine": "remote",
    "project": "D:\\repo\\sample-app",
    "timestamp": "2026-10-11T19:31:07.197+00:00",
    "role": "assistant",
    "kind": "text",
    "channel": "final",
    "snippet": "Matching text...",
    "path": "ssh://.../UUID.jsonl",
    "line_no": 3555,
    "source_ref": "Claude JSONL · line 3555"
  }],
  "offset": 0,
  "has_more": true,
  "total": 11,
  "total_exact": false,
  "page_count": 2,
  "elapsed_ms": 140
}
```

Read full text with `/api/message`. The optional snippet markers `\ue000` and `\ue001` delimit highlights. Semantic results can include `distance`, hybrid results `fusion_score`. Similarity is not a probability. Date sorting in these modes applies to the nearest candidates. Vector coverage may be partial even when the full text is searchable.

When `total_exact=false`, the total is a lower bound and the page count may grow. With `candidate_total=true`, totals refer to selected candidates and `total_exact` may be absent. An empty global search sets `recent_requests=true` and returns exact counts after filtering and grouping. A query without searchable words can return only `results` and `has_more`.

```powershell
if ($result.has_more) {
    $filters['offset'] = [int]$result.offset + [int]$filters.limit
    $result = Get-LogsApi '/api/search' $filters
}
```

Results can shift during imports. After a forced reimport, message IDs may change. Save the session ID, timestamp and source alongside the ID.

## Messages and sessions

### GET /api/message

Pass numeric `id`, a Unicode character offset `start` (default 0) and `limit` (1–50,000, default 20,000). The response contains metadata, `text`, `text_length`, `start`, `next_start` and `has_more`. With the Python helper above:

```python
message_id = result["results"][0]["id"]
parts, start = [], 0
while True:
    chunk = get("/api/message", id=message_id, start=start, limit=20000)
    parts.append(chunk["text"])
    if not chunk["has_more"]:
        break
    start = chunk["next_start"]
text = "".join(parts)
```

### GET /api/context

Pass message `id` and `radius` (1–30, default 5). Returns `selected_id`, up to that many neighbors on each side in the same session and file, and the selected record if it matches. Each text is capped at 4,000 characters.

### GET /api/session

Use the full session `id` from search, including any namespace. Supply a zero-based `page`, or `-1` for the last page. An optional `anchor` selects the page containing a message and may include it despite the active filters. Set `include_subagents=1` to include descendants in chronological order.

```powershell
$session = Get-LogsApi '/api/session' @{
    id = '00000000-0000-4000-8000-000000000001.jsonl'
    page = 0
    types = ConvertTo-Json -Compress -InputObject @('text')
}
$session.messages
```

Read `messages`, `session_id`, `page`, `page_count`, `total`, `has_more`, `selected_id`, `final_message_id` and `session`. The session metadata distinguishes `launch_project`, `project` and the favorite `title`. Search exclusions do not restrict direct access. Standard pages contain up to 30 messages of up to 4,000 characters. The endpoint ignores `limit`. Omit UI-only `viewport_height` and `viewport_width` for stable pagination.

Both endpoints accept `authors` (user or agent, including tools and turn endings) and `types` (text, reasoning, tool or turn_end). An empty authors array hides everything. An empty types array includes all types. Text includes final replies. Legacy `categories` and `final` remain supported.

### GET /api/final?id=123

Returns `found`, `message_id` and, on success, `same_turn`. The search uses the turn ID when available, otherwise the next final reply in the same session and file. Retrieve the text separately with `/api/message`.

## Favorites

`GET /api/favorites` returns `sessions` with session ID, agent, machine, project, launch project, title and timestamps. Favorites are shared across clients of this database.

```powershell
$body = @{ session_id = 'claude:UUID'; favorite = $true } | ConvertTo-Json
Invoke-RestMethod "$base/api/favorites" -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

Send `POST /api/favorites` with `session_id` and either `favorite` (boolean) or `title`. Adding twice keeps the original title and date. To restore the automatic name, send an empty title. Titles are trimmed and limited to 160 characters without control characters or newlines. Renaming a missing favorite returns 404.

## Synchronization and scheduling

- `GET /api/schedule` returns `supported` and, where available, `installed`, start and end hours and the time zone.
- `POST /api/schedule` with `{"operation":"install","start_hour":3,"end_hour":7,"timezone":"UTC"}` saves the window and installs a daily Windows task. Hours must be integers from 0 to 23 with start before end. Use `local` for server time. Send `{"operation":"remove"}` to remove the task and keep the settings.
- `POST /api/sync` with `{}` starts a manual refresh with a 240-second budget, even outside the window. HTTP 202 returns the run ID. HTTP 409 returns the current ID if the UI, CLI or scheduler already holds the lock.
- `GET /api/sync` takes zero-based `page` and `page_size` (1–50, default 8). It returns `runs`, `active`, totals, page metadata and `scheduled_log`. Older summaries have `legacy:true`. Archived imports may lack vector results.
- `GET /api/sync?id=<UUID>` returns a run and the last 128 KiB of its log. Logs live under `data/sync-logs/`, separate from `data/agent-logs.sync.db`.

## Status and local controls

| Request | Response or action |
| --- | --- |
| GET /api/version | Application version |
| GET /api/help | Machine-readable routes, parameters and a sample URL |
| GET /api/status | Counts, projects, agents, machines, sources, latest import and vector coverage |
| GET /api/statistics | Database-wide usage, token and cache statistics. Missing usage is unknown, not zero. |
| GET /api/project | Server project folder path and URI |
| POST /api/project/open | Send `{}` to open the fixed project folder in Windows Explorer. Custom paths are rejected. |

## Cancellation and errors

Pass a new UUID as `request_id` for each search. Cancel it from another request:

```powershell
Get-LogsApi '/api/search/cancel' @{ request_id = 'SAME-UUID' }
```

`{"cancelled":true}` acknowledges cancellation. The current model call may finish first. Set a 60-second client timeout for the 45-second search budget. Errors return `{"error":"description"}`.

| HTTP | Meaning |
| --- | --- |
| 400 | Invalid input, JSON or UUID, or ambiguous session ID |
| 403 | Host, Origin or cross-site request rejected |
| 404 | Unknown route or missing record, session or favorite |
| 409 | Search cancelled or sync already running |
| 500 | See `data/server.log` |
| 503 | Busy database, timeout or unavailable model or GPU. Retry with text search if necessary. |

## CLI and MCP

Use the CLI without starting the web server. Check `python -m scripts --help` for options, which differ from HTTP parameters.

```powershell
.\.venv\Scripts\python.exe -m scripts search 'mono' --mode words --agent claude --sort date_desc --limit 10
.\.venv\Scripts\python.exe -m scripts message 123 --start 0
.\.venv\Scripts\python.exe -m scripts context 123
.\.venv\Scripts\python.exe -m scripts final 123
.\.venv\Scripts\python.exe -m scripts session 'claude:UUID' --page 0
```

`python -m scripts refresh --max-seconds 240` reports per-source imports, per-machine vector counts and timings. Add `--text` for a readable report. The [manual launcher](../scripts/refresh.ps1) also writes `data/manual-refresh.log`.

Configure your MCP client to launch the following process with absolute paths. It exchanges JSON-RPC over stdio and exits when the client closes the connection. Set `AGENT_LOGS_CONFIG` to an absolute JSON path to override the default config.

```powershell
.\.venv\Scripts\python.exe .\scripts\mcp_server.py
```

The read-only tools are `investigate_history`, `read_history_message`, `read_history_context` and `history_index_health`. To investigate directly from the CLI:

```powershell
.\.venv\Scripts\python.exe -m scripts health
.\.venv\Scripts\python.exe -m scripts investigate 'window dragging' --limit 5
```
