"""Consistent counts for the whole stored history, independent of search filters."""
from datetime import datetime,timezone
import json

from .db import connect
from .usage import METRICS

TYPES=('user','assistant','final','reasoning','tool_call','tool_output','turn_end','other')


def nullable_sum(items,key):
    values=[item.get(key) for item in items if item.get(key) is not None]
    return sum(values) if values else None


def usage_statistics(con):
    sums=','.join('sum('+k+') AS '+k for k in METRICS)
    common='count(*) AS records,count(DISTINCT session_id) AS sessions,'+sums+",sum(CASE WHEN granularity='request' THEN 1 ELSE 0 END) AS requests,sum(CASE WHEN granularity='counter_delta' THEN 1 ELSE 0 END) AS counter_deltas,sum(CASE WHEN input_total IS NOT NULL AND cache_read IS NOT NULL THEN input_total END) AS cache_ratio_input,sum(CASE WHEN input_total IS NOT NULL AND cache_read IS NOT NULL THEN cache_read END) AS cache_ratio_read,sum(json_extract(details_json,'$.retry_count')) AS retries,sum(json_extract(details_json,'$.context_exceeded')) AS context_exceeded,sum(json_extract(details_json,'$.cancelled_by_user')) AS cancellations"
    agents=[dict(r) for r in con.execute('SELECT agent,'+common+' FROM usage_calls GROUP BY agent')]
    models=[dict(r) for r in con.execute('SELECT agent,model,provider,'+common+' FROM usage_calls GROUP BY agent,model,provider ORDER BY agent,input_total DESC')]
    for item in agents+models:
        item['cache_hit_percent']=round(100*item['cache_ratio_read']/item['cache_ratio_input'],2) if item['cache_ratio_input'] else None
    total={k:nullable_sum(agents,k) for k in METRICS}
    total.update({k:sum(a[k] for a in agents) for k in ('records','sessions','requests','counter_deltas')})
    total_input=nullable_sum(agents,'cache_ratio_input');total_read=nullable_sum(agents,'cache_ratio_read')
    total['cache_hit_percent']=round(100*total_read/total_input,2) if total_input else None
    for key in ('retries','context_exceeded','cancellations'):total[key]=nullable_sum(agents,key)
    fields=('reported_cost_usd','api_duration_ms','api_no_retries_ms','tool_duration_ms','total_duration_ms','lines_added','lines_removed')
    states=[dict(r) for r in con.execute('SELECT agent,count(*) AS sessions,'+','.join('sum('+k+') AS '+k for k in fields)+',sum(unknown_model_cost) AS unknown_model_sessions FROM usage_session_states GROUP BY agent')]
    state_total={k:nullable_sum(states,k) for k in fields};state_total.update(sessions=sum(s['sessions'] for s in states),unknown_model_sessions=sum(s['unknown_model_sessions'] or 0 for s in states))
    limits=[dict(r) for r in con.execute('SELECT * FROM usage_limits ORDER BY agent,machine,window')]
    coverage=dict(con.execute("SELECT count(*) AS files,count(CASE WHEN u.offset>=f.size AND u.generation=f.generation THEN 1 END) AS scanned_files FROM files f LEFT JOIN usage_checkpoints u ON u.file_id=f.id WHERE f.agent='codex'").fetchone())
    return dict(agents=agents,totals=total,models=models,reported_states=states,reported_state_totals=state_total,limits=limits,codex_backfill=coverage)


def statistics(database):
    con=connect(database,readonly=True)
    try:
        con.execute('BEGIN')
        has_vectors=bool(con.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_messages'").fetchone())
        join='LEFT JOIN semantic_messages v ON v.message_id=m.id' if has_vectors else ''
        indexed="sum(CASE WHEN eligible AND indexed THEN 1 ELSE 0 END)" if has_vectors else '0'
        indexed_column='v.message_id IS NOT NULL AS indexed,' if has_vectors else ''
        type_counts=','.join(f"sum(CASE WHEN category='{kind}' THEN 1 ELSE 0 END) AS {kind}" for kind in TYPES)
        rows=con.execute(f'''WITH classified AS (
            SELECT m.session_id,m.file_id,m.project,m.timestamp,s.provider,s.is_internal,
                   {indexed_column}
                   (s.is_internal=0 AND m.role IN ('user','assistant','tool') AND m.kind<>'session_context') AS eligible,
                   CASE WHEN m.kind='turn_end' THEN 'turn_end'
                        WHEN m.kind='reasoning' THEN 'reasoning'
                        WHEN m.role='user' THEN 'user'
                        WHEN m.role='assistant' AND m.kind='text' AND m.channel='final' THEN 'final'
                        WHEN m.role='assistant' AND m.kind='text' THEN 'assistant'
                        WHEN m.kind='tool_call' THEN 'tool_call'
                        WHEN m.kind='tool_output' THEN 'tool_output'
                        ELSE 'other' END AS category
            FROM messages m JOIN sessions s ON s.id=m.session_id {join} WHERE NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id))
            SELECT provider AS agent,count(*) AS messages,count(DISTINCT session_id) AS sessions,
                   count(DISTINCT file_id) AS files,count(DISTINCT NULLIF(project,'')) AS projects,
                   sum(is_internal) AS internal_messages,
                   count(DISTINCT CASE WHEN is_internal THEN session_id END) AS internal_sessions,
                   min(NULLIF(timestamp,'')) AS first_at,max(NULLIF(timestamp,'')) AS last_at,
                   sum(eligible) AS semantic_eligible,{indexed} AS semantic_indexed,{type_counts}
            FROM classified GROUP BY provider ORDER BY provider''').fetchall()
        agents=[]
        for row in rows:
            item=dict(row)
            item['types']={kind:item.pop(kind) for kind in TYPES}
            item['semantic_units']=0
            agents.append(item)
        if has_vectors:
            units={r[0]:r[1] for r in con.execute("SELECT s.provider,count(*) FROM semantic_units u JOIN messages m ON m.id=u.message_id JOIN sessions s ON s.id=m.session_id WHERE s.is_internal=0 AND m.role IN ('user','assistant','tool') AND m.kind<>'session_context' AND NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id) GROUP BY s.provider")}
            for item in agents:item['semantic_units']=units.get(item['agent'],0)
        totals={key:sum(a[key] for a in agents) for key in ('messages','sessions','internal_messages','internal_sessions','semantic_eligible','semantic_indexed','semantic_units')}
        # A project (or file) shared by sources is counted once in the total.
        projects,files=con.execute("SELECT count(DISTINCT NULLIF(project,'')),count(DISTINCT file_id) FROM messages m WHERE NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id)").fetchone()
        totals['shared_history_copies']=con.execute('SELECT count(*) FROM claude_message_duplicates').fetchone()[0]
        totals['stored_messages']=totals['messages']+totals['shared_history_copies']
        totals.update(projects=projects,files=files,types={kind:sum(a['types'][kind] for a in agents) for kind in TYPES})
        totals['first_at']=min((a['first_at'] for a in agents if a['first_at']),default=None)
        totals['last_at']=max((a['last_at'] for a in agents if a['last_at']),default=None)
        usage=usage_statistics(con)
        source_rows=[dict(r) for r in con.execute('SELECT s.*,count(DISTINCT f.id) AS files,count(DISTINCT CASE WHEN f.offset>=f.size THEN f.id END) AS complete_files,count(DISTINCT m.id) AS messages,count(DISTINCT m.session_id) AS sessions FROM ingest_sources s LEFT JOIN files f ON f.source_id=s.id LEFT JOIN messages m ON m.file_id=f.id AND NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id) GROUP BY s.id ORDER BY s.agent,s.machine,s.id')]
        for source in source_rows:source['inventory']=json.loads(source['location']).get('inventory',{})
        machines=[dict(r) for r in con.execute('SELECT s.provider AS agent,f.machine,count(*) AS messages,count(DISTINCT s.id) AS sessions FROM messages m JOIN sessions s ON s.id=m.session_id JOIN files f ON f.id=m.file_id WHERE NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id) GROUP BY s.provider,f.machine ORDER BY s.provider,f.machine')]
        return dict(agents=agents,totals=totals,usage=usage,sources=source_rows,machines=machines,generated_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
    finally:con.close()
