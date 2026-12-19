"""Normalize recorded counters; no inferred token counts or invented prices."""
import hashlib,json,math,time

from .ingest import normalize_time
from .sources import session_id

TOKEN_FIELDS=('input_total','input_uncached','cache_read','cache_write','cache_write_5m','cache_write_1h','output','reasoning')
METRICS=TOKEN_FIELDS+('duration_ms','ttft_ms','web_search_requests','web_fetch_requests','reported_cost_usd')


def number(value):
    if value is None or isinstance(value,bool):return None
    try:
        value=float(value)
        return value if math.isfinite(value) and value>=0 else None
    except (ValueError,TypeError,OverflowError):return None


def count(value):
    value=number(value)
    return int(value) if value is not None else None


def normalize(agent,raw):
    value={key:None for key in METRICS}
    if agent=='claude':
        ordinary=count(raw.get('input_tokens'));read=count(raw.get('cache_read_input_tokens'))
        ttl=raw.get('cache_creation') or {}
        write=count(raw.get('cache_creation_input_tokens'))
        value['cache_write_5m']=count(ttl.get('ephemeral_5m_input_tokens'))
        value['cache_write_1h']=count(ttl.get('ephemeral_1h_input_tokens'))
        if write is None and any(value[k] is not None for k in ('cache_write_5m','cache_write_1h')):
            write=sum(value[k] or 0 for k in ('cache_write_5m','cache_write_1h'))
        value.update(input_total=ordinary+(read or 0)+(write or 0) if ordinary is not None else None,
                     input_uncached=ordinary,cache_read=read,cache_write=write,
                     output=count(raw.get('output_tokens')),reasoning=count((raw.get('output_tokens_details') or {}).get('thinking_tokens')))
        server=raw.get('server_tool_use') or {}
        value.update(web_search_requests=count(server.get('web_search_requests')),web_fetch_requests=count(server.get('web_fetch_requests')))
    else:
        total=count(raw.get('input_tokens',raw.get('inputTokens')))
        read=count(raw.get('cached_input_tokens',raw.get('cache_read_input_tokens',raw.get('cacheReadTokens'))))
        write=count(raw.get('cache_creation_input_tokens'))
        value.update(input_total=total,cache_read=read,cache_write=write,
                     input_uncached=max(0,total-(read or 0)-(write or 0)) if total is not None and read is not None else None,
                     output=count(raw.get('output_tokens',raw.get('outputTokens'))),
                     reasoning=count(raw.get('reasoning_output_tokens',raw.get('reasoning_tokens',raw.get('reasoningTokens')))))
    return value


def put_usage(con,key,agent,machine,session,file_id,turn,timestamp,metrics,model='unknown',provider='',granularity='request',
              status='',request_kind='',effort='',speed='',details=None,revision_time=''):
    old=con.execute('SELECT * FROM usage_calls WHERE id=?',(key,)).fetchone()
    revision_time=normalize_time(revision_time or timestamp)
    if old and (old['revision_time']>revision_time or (old['revision_time']==revision_time and
            (old['input_total'] or 0)+(old['output'] or 0)>(metrics.get('input_total') or 0)+(metrics.get('output') or 0))):return
    if old and agent=='claude':
        metrics={k:max(old[k],metrics[k]) if old[k] is not None and metrics.get(k) is not None else old[k] if metrics.get(k) is None else metrics[k] for k in METRICS}
        if old['status']=='end_turn':status='end_turn'
    columns=('id','agent','machine','session_id','file_id','turn_id','timestamp','model','provider','granularity')+METRICS+('status','request_kind','effort','speed','details_json','revision_time')
    values=(key,agent,machine,session,file_id,turn,normalize_time(timestamp),str(model or 'unknown'),str(provider or ''),granularity)+tuple(metrics.get(k) for k in METRICS)+(status,request_kind,effort,speed,json.dumps(details or {},ensure_ascii=False),revision_time)
    updated=tuple(k for k in columns[1:] if k not in ('machine','file_id'))
    con.execute('INSERT INTO usage_calls('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+') ON CONFLICT(id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in updated)+' WHERE '+' OR '.join('usage_calls.'+k+' IS NOT excluded.'+k for k in updated),values)


def codex_delta(info,previous):
    total=info.get('total_token_usage') or {}
    last=info.get('last_token_usage') or {}
    delta={};new=dict(previous)
    for key in ('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens'):
        current=count(total.get(key));prior=previous.get(key)
        if current is None:delta[key]=None;continue
        if prior is None:
            observed=count(last.get(key));amount=observed if observed is not None else current
        else:amount=current-prior if current>=prior else current
        delta[key]=max(0,amount);new[key]=current
    return normalize('codex',delta),new


def scan_codex_usage(con,path,file,source,config,stats,deadline=None,force=False):
    previous=con.execute('SELECT * FROM usage_checkpoints WHERE file_id=?',(file['id'],)).fetchone()
    reset=force or not previous or previous['generation']!=file['generation'] or previous['offset']>path.stat().st_size
    if reset:
        offset=line=0;state=dict(previous={},model='unknown',turn='',session=file['session_id'] or '',effort='')
        with con:con.execute("DELETE FROM usage_calls WHERE file_id=? AND agent='codex'",(file['id'],))
    else:
        offset=previous['offset'];line=previous['line_no'];state=json.loads(previous['state_json'])
    initial=offset
    with path.open('rb') as handle:
        handle.seek(offset);batch=0
        while not deadline or time.monotonic()<deadline:
            raw=handle.readline(config['max_record_bytes']+1)
            if not raw:break
            oversized=len(raw)>config['max_record_bytes']
            while oversized and raw and not raw.endswith(b'\n'):raw=handle.readline(1024*1024)
            if not raw.endswith(b'\n'):break
            offset=handle.tell();line+=1;batch+=1
            if not oversized and any(word in raw for word in (b'token_count',b'turn_context',b'session_meta',b'task_started')):
                try:
                    record=json.loads(raw);payload=record.get('payload') or {};kind=record.get('type')
                    if kind=='session_meta' and payload.get('id'):
                        sid=session_id('codex',payload['id'],source);state['session']=sid
                    elif kind=='turn_context':
                        state['model']=payload.get('model') or state.get('model','unknown')
                        state['effort']=payload.get('effort') or payload.get('reasoning_effort') or ''
                        state['turn']=payload.get('turn_id') or state.get('turn','')
                    elif kind=='event_msg' and payload.get('type')=='task_started':state['turn']=payload.get('turn_id') or state.get('turn','')
                    elif kind=='event_msg' and payload.get('type')=='token_count' and payload.get('info'):
                        metrics,new=codex_delta(payload['info'],state.get('previous',{}));state['previous']=new
                        if any(metrics[k] for k in ('input_total','output','reasoning')) and state.get('session'):
                            stamp=record.get('timestamp','');identity=json.dumps([state['session'],stamp or line,payload['info'].get('total_token_usage')],sort_keys=True)
                            key='codex:usage:'+hashlib.sha256(identity.encode()).hexdigest()
                            put_usage(con,key,'codex',source['machine'],state['session'],file['id'],state.get('turn',''),stamp,metrics,
                                      model=state.get('model','unknown'),granularity='counter_delta',effort=state.get('effort',''))
                            stats['usage_records']=stats.get('usage_records',0)+1
                        for window,item in (payload.get('rate_limits') or {}).items():
                            if isinstance(item,dict) and 'used_percent' in item:
                                resets=item.get('resets_at')
                                from .zcode import stamp as zstamp
                                resets=zstamp(resets*1000) if isinstance(resets,(float,int)) else normalize_time(resets)
                                con.execute('INSERT INTO usage_limits VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source_id,window) DO UPDATE SET observed_at=excluded.observed_at,used_percent=excluded.used_percent,window_minutes=excluded.window_minutes,resets_at=excluded.resets_at WHERE excluded.observed_at>=usage_limits.observed_at',
                                            (source['id'],'codex',source['machine'],window,normalize_time(record.get('timestamp')),number(item.get('used_percent')),count(item.get('window_minutes')),resets))
                except (ValueError,TypeError,AttributeError):stats['usage_errors']=stats.get('usage_errors',0)+1
            if batch>=100:
                con.execute('INSERT INTO usage_checkpoints VALUES(?,?,?,?,?) ON CONFLICT(file_id) DO UPDATE SET generation=excluded.generation,offset=excluded.offset,line_no=excluded.line_no,state_json=excluded.state_json',
                            (file['id'],file['generation'],offset,line,json.dumps(state)))
                con.commit();batch=0
        con.execute('INSERT INTO usage_checkpoints VALUES(?,?,?,?,?) ON CONFLICT(file_id) DO UPDATE SET generation=excluded.generation,offset=excluded.offset,line_no=excluded.line_no,state_json=excluded.state_json',
                    (file['id'],file['generation'],offset,line,json.dumps(state)));con.commit()
    stats['usage_bytes_read']=stats.get('usage_bytes_read',0)+offset-initial


def import_codex_usage(con,config,sources,stats,deadline=None,force=False,progress=None):
    source_map={s['id']:s for s in sources}
    rows=con.execute("SELECT f.* FROM files f LEFT JOIN usage_checkpoints u ON u.file_id=f.id WHERE f.agent='codex' ORDER BY CASE WHEN u.file_id IS NULL OR u.offset<>f.size THEN 0 ELSE 1 END,f.mtime_ns DESC").fetchall()
    last_report=time.monotonic()
    for file in rows:
        if deadline and time.monotonic()>=deadline:stats['usage_backfill_paused']=True;break
        source=source_map.get(file['source_id'])
        if not source:continue
        from pathlib import Path
        path=Path(file['path'])
        if not path.exists():continue
        scan_codex_usage(con,path,file,source,config,stats,deadline,force)
        if progress and time.monotonic()-last_report>15:
            progress(dict(source='Codex usage',bytes_read=stats.get('usage_bytes_read',0),records=stats.get('usage_records',0)));last_report=time.monotonic()
