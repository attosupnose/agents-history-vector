"""Small, evidence-linked responses for agents investigating past conversations."""

import json
import time
from datetime import datetime, timezone

from . import __version__
from .db import connect
from .search import context, read_message, search


def index_health(database):
    """Return index freshness without the full status endpoint's global scans."""
    started = time.monotonic()
    con = connect(database, readonly=True)
    try:
        run = con.execute(
            "SELECT id,started_at,finished_at,status,stats_json FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        sources = [dict(row) for row in con.execute(
            "SELECT id,agent,machine,status,updated_at,last_success_at,error "
            "FROM ingest_sources WHERE enabled=1 ORDER BY agent,machine,id"
        )]
        errors = con.execute("SELECT count(*) FROM import_errors").fetchone()[0]
        last_run = None
        age_seconds = None
        if run:
            stats = json.loads(run["stats_json"])
            last_run = {
                "id": run["id"], "started_at": run["started_at"],
                "finished_at": run["finished_at"], "status": run["status"],
                "messages_added": stats.get("messages_added"),
                "errors": stats.get("errors"),
            }
            if run["finished_at"]:
                finished = datetime.fromisoformat(run["finished_at"].replace("Z", "+00:00"))
                if finished.tzinfo is not None:
                    age_seconds = max(0, int((datetime.now(timezone.utc) - finished).total_seconds()))
        return {
            "version": __version__, "last_run": last_run,
            "age_seconds": age_seconds, "import_errors": errors,
            "sources": sources,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        }
    finally:
        con.close()


def _session_tail(con, session_id, match_id):
    rows = con.execute(
        "SELECT m.id,m.timestamp,m.role,m.channel,substr(m.text,1,900) AS text,"
        "m.line_no,m.source_ref,COALESCE(NULLIF(f.origin_path,''),f.path) AS path "
        "FROM messages m JOIN files f ON f.id=m.file_id "
        "WHERE m.session_id=? AND m.kind='text' "
        "AND (m.role='user' OR (m.role='assistant' AND m.channel='final')) "
        "ORDER BY m.timestamp DESC,m.id DESC LIMIT 6", (session_id,)
    ).fetchall()
    tail = [dict(row) for row in reversed(rows)]
    return tail, any(row["id"] > match_id and row["role"] == "user" for row in tail)


def investigate(database, query, limit=5, since="", until="", engines=None,
                machines=None, projects=None):
    """Find human conversation matches first and include evidence from their sessions.

    The tail is evidence to inspect, not a computed claim that an issue was fixed.
    """
    if not isinstance(query, str):
        raise ValueError("Запрос должен быть строкой")
    query = query.strip()
    if not query or len(query) > 1000:
        raise ValueError("Укажи запрос длиной от 1 до 1000 символов")
    limit = max(1, min(int(limit), 10))
    started = time.monotonic()
    selected = []
    seen = set()
    strategies = []
    stages = []
    if len(query) >= 3:
        stages.append(("literal_user", "substring", ["user"], None))
    stages.append(("words_user", "words", ["user"], None))
    if len(query) >= 3:
        stages.append(("literal_agent", "substring", ["agent"], ["assistant"]))
    stages.append(("words_agent", "words", ["agent"], ["assistant"]))
    for label, mode, authors, categories in stages:
        if len(selected) >= limit:
            break
        result = search(
            database, query, mode=mode, since=since, until=until,
            engines=engines, machines=machines, projects=projects,
            authors=authors, categories=categories, group_threads=True,
            limit=max(20, limit * 5), sort="relevance", count_total=False,
        )
        strategies.append(label)
        for row in result.get("results", []):
            if row["session_id"] not in seen:
                seen.add(row["session_id"])
                selected.append((label, row))
                if len(selected) >= limit:
                    break
    con = connect(database, readonly=True)
    try:
        stories = []
        for strategy, hit in selected:
            full = read_message(database, hit["id"], limit=1800)
            neighbors = context(database, hit["id"], radius=2, types=["text"])["messages"]
            tail, later_user = _session_tail(con, hit["session_id"], hit["id"])
            stories.append({
                "strategy": strategy,
                "match": {
                    "id": hit["id"], "session_id": hit["session_id"],
                    "timestamp": hit["timestamp"], "agent": hit["agent"],
                    "machine": hit["machine"], "project": hit["project"],
                    "role": hit["role"], "snippet": hit["snippet"],
                    "text": full["text"], "text_length": full["text_length"],
                    "path": hit["path"], "line_no": hit["line_no"],
                    "source_ref": hit["source_ref"],
                },
                "nearby_text": [
                    {"id": item["id"], "timestamp": item["timestamp"],
                     "role": item["role"], "channel": item["channel"],
                     "text": item["text"][:900]}
                    for item in neighbors if item["id"] != hit["id"]
                ],
                "session_tail": tail,
                "later_user_message_in_tail": later_user,
            })
        return {
            "query": query, "strategies": strategies, "stories": stories,
            "note": "Session tail may discuss another topic. Verify chronology and user feedback before stating an outcome.",
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        }
    finally:
        con.close()
