"""Read Zcode's canonical SQLite snapshot, then fill missing turns from modelIO.

Source databases are opened read-only; request headers and repeated SDK histories
are deliberately never copied into the index.
"""
import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from .parser import chunk_text, text_content
from .redact import redact
from .sources import session_id as scoped_session_id,tag_file


def stamp(value):
    if not value:
        return ''
    try:
        if isinstance(value,(float,int)):
            return datetime.fromtimestamp(value/1000,timezone.utc).isoformat(timespec='milliseconds')
        return datetime.fromisoformat(str(value).replace('Z','+00:00')).astimezone(timezone.utc).isoformat(timespec='milliseconds')
    except (ValueError,OverflowError,OSError):
        return ''


def sha(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def put(con, config, stats, key, file_id, session, line, part, project, timestamp,
        role, kind, text, turn='', channel='', call='', ref='',engine='zcode',generation=1):
    text=redact(str(text or ''))
    if not text:
        return
    old=con.execute('SELECT id,text,channel,turn_id,timestamp FROM messages WHERE source_key=?',(key,)).fetchone()
    if old and engine=='claude':
        if stamp(timestamp)<old['timestamp'] or (old['text']!=text and old['text'].startswith(text) and old['channel']=='final'):return
        if old['channel']=='final' and kind=='text':channel='final'
        if old['text']==text:
            if old['channel']!=channel or (not old['turn_id'] and turn):
                con.execute('UPDATE messages SET channel=?,turn_id=CASE WHEN turn_id=\'\' THEN ? ELSE turn_id END WHERE id=?',(channel,turn,old['id']))
            stats['claude_duplicate_blocks']=stats.get('claude_duplicate_blocks',0)+1
            return
    values=(session,file_id,generation,line,0,part,stamp(timestamp),role,kind,channel,call,project,text,turn,key,ref)
    if old:
        message_id=old['id']
        con.execute('UPDATE messages SET session_id=?,file_id=?,generation=?,line_no=?,byte_offset=?,part=?,timestamp=?,role=?,kind=?,channel=?,call_id=?,project=?,text=?,turn_id=?,source_key=?,source_ref=? WHERE id=?',values+(message_id,))
        if old['text']==text:
            return
        con.execute('DELETE FROM chunks WHERE message_id=?',(message_id,))
        stats[engine+'_messages_updated']=stats.get(engine+'_messages_updated',0)+1
    else:
        message_id=con.execute('INSERT INTO messages(session_id,file_id,generation,line_no,byte_offset,part,timestamp,role,kind,channel,call_id,project,text,turn_id,source_key,source_ref) VALUES('+','.join('?' for _ in values)+')',values).lastrowid
        stats['messages_added']+=1
        stats[engine+'_messages_added']=stats.get(engine+'_messages_added',0)+1
    con.executemany('INSERT INTO chunks(message_id,ordinal,text) VALUES(?,?,?)',
                    ((message_id,i,t) for i,t in enumerate(chunk_text(text,config['chunk_chars'],config['chunk_overlap']))))


def source_file(con,path,source=None):
    con.execute('INSERT OR IGNORE INTO files(path,parser_version) VALUES(?,100)',(str(path),))
    row=con.execute('SELECT * FROM files WHERE path=?',(str(path),)).fetchone()
    if source:tag_file(con,row['id'],source,path)
    return row


def import_database(con,config,stats,deadline=None,force=False,progress=None):
    path=Path(config['zcode']['database'])
    if not config['zcode']['database'] or not path.is_file():
        stats['zcode_database_missing']=True
        return {},set()
    src=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)
    src.row_factory=sqlite3.Row
    src.execute('PRAGMA query_only=ON')
    src.execute('BEGIN')
    prefix='zcode:db:'+sha(str(path.resolve()))[:16]+':'
    sessions={}
    covered=set()
    source=config.get('active_source') or dict(id='local-zcode',agent='zcode',machine='local',namespace='')
    zsid=lambda raw:scoped_session_id('zcode',raw,source)
    try:
        file=source_file(con,path,source)
        for row in src.execute('SELECT * FROM session'):
            row=dict(row)
            project=redact(row['directory'] or '')
            sessions[row['id']]=project
            con.execute('INSERT INTO sessions(id,provider,source_id,project,started_at,machine) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET project=excluded.project',
                        (zsid(row['id']),'zcode',row['id'],project,stamp(row['time_created']),source['machine']))
            con.execute('UPDATE sessions SET is_subagent=?,parent_session_id=? WHERE id=?',(int(bool(row.get('parent_id'))),zsid(row['parent_id']) if row.get('parent_id') else '',zsid(row['id'])))
            con.execute("UPDATE sessions SET launch_project=? WHERE id=? AND launch_project=''",(project,zsid(row['id'])))
        turns={r['turn_id']:dict(r) for r in src.execute('SELECT rowid AS source_row,* FROM turn_usage')}
        user_turn={t['user_message_id']:t['turn_id'] for t in turns.values()}
        model_turn={r['assistant_message_id']:r['turn_id'] for r in src.execute('SELECT assistant_message_id,turn_id FROM model_usage WHERE assistant_message_id IS NOT NULL')}
        from .usage import normalize,number,count,put_usage
        for row in src.execute('SELECT * FROM model_usage'):
            row=dict(row)
            if not row.get('id') or row.get('session_id') not in sessions:continue
            metrics=normalize('zcode',row)
            metrics.update(duration_ms=number(row.get('duration_ms')),ttft_ms=number(row.get('time_to_first_token_ms')))
            details={k:row.get(k) for k in ('attempt_index','tool_call_count','provider_total_tokens','computed_total_tokens','retry_count','retryable','cancelled_by_user','context_exceeded') if isinstance(row.get(k),(int,float,bool))}
            details['logical_request_id']=str(row.get('logical_request_id') or '')
            put_usage(con,'zcode:usage:'+source.get('namespace','')+':'+row['id'],'zcode',source['machine'],zsid(row['session_id']),file['id'],row.get('turn_id') or '',stamp(row.get('started_at')),metrics,
                      model=row.get('model_id'),provider=row.get('provider_id'),status=row.get('status') or '',request_kind=row.get('query_source') or '',effort=row.get('variant') or '',details=details,revision_time=stamp(row.get('completed_at') or row.get('started_at')))
        con.commit()
        messages={}
        for r in src.execute('SELECT rowid AS source_row,id,session_id,time_created,time_updated,data FROM message'):
            data=json.loads(r['data'])
            turn=(data.get('anchor') or {}).get('turnId') or user_turn.get(r['id']) or model_turn.get(r['id']) or ''
            role=data.get('role','system')
            semantics=data.get('semantics') or {}
            if role=='user' and (semantics.get('origin') not in (None,'real_user') or semantics.get('kind') not in (None,'user_prompt')):
                role='system'
            messages[r['id']]=dict(r,role=role,turn=turn,finish=data.get('finish') or '',parent=data.get('parentID') or '')
        for m in messages.values():
            if not m['turn']:
                m['turn']=user_turn.get(m['parent'],'')
            if m['turn']:
                covered.add((m['session_id'],m['turn']))
        # Map the last assistant text of each completed turn to Final even when
        # the writer omitted finish='stop'. Tools and thoughts remain separate.
        finals={}
        for r in src.execute("SELECT p.id,p.message_id FROM part p WHERE json_extract(p.data,'$.type')='text' ORDER BY p.rowid"):
            m=messages.get(r['message_id'])
            if m and m['role']=='assistant' and m['turn'] in turns and turns[m['turn']]['status']=='completed':
                finals[m['turn']]=r['id']
        known={r['source_key']:r['revision'] for r in con.execute('SELECT * FROM source_entities WHERE source_key LIKE ?',(prefix+'part:%',))}
        live=set()
        processed=0
        paused=False
        for r in src.execute('SELECT rowid AS source_row,id,message_id,session_id,time_created,time_updated,data FROM part ORDER BY rowid'):
            if deadline and time.monotonic()>=deadline:
                paused=True
                break
            key=prefix+'part:'+r['id']
            live.add(key)
            m=messages.get(r['message_id'])
            if not m:
                continue
            project=sessions.get(m['session_id'],'')
            revision=sha(r['data']+str(m['time_updated'])+m['finish']+m['turn']+project+str(finals.get(m['turn'])==r['id']))
            if not force and known.get(key)==revision:
                continue
            data=json.loads(r['data']);kind=data.get('type')
            base=dict(key=key,file_id=file['id'],session=zsid(m['session_id']),line=m['source_row'],part=r['source_row']*3,
                      project=project,timestamp=(data.get('time') or {}).get('start') or r['time_created'],turn=m['turn'],ref='SQLite · part:'+r['id'])
            generated=[]
            if kind in ('text','reasoning'):
                role=m['role']
                final=role=='assistant' and kind=='text' and (m['finish'] in ('stop','completed') or finals.get(m['turn'])==r['id'])
                generated.append(dict(base,role=role,kind='session_context' if role=='system' else kind,
                                      channel='final' if final else 'analysis' if kind=='reasoning' else '',text=data.get('text','')))
            elif kind=='tool':
                state=data.get('state') or {}
                generated.append(dict(base,role='tool',kind='tool_call',call=data.get('callID',''),text=(data.get('tool') or 'tool')+'\n'+text_content(state.get('input'))))
                output=state.get('output') or state.get('error')
                if output:
                    generated.append(dict(base,key=key+':output',part=base['part']+1,role='tool',kind='tool_output',call=data.get('callID',''),text=text_content(output)))
            expected={v['key'] for v in generated if v['text']}
            with con:
                for old in con.execute('SELECT id,source_key FROM messages WHERE source_key IN (?,?)',(key,key+':output')).fetchall():
                    if old['source_key'] not in expected:
                        con.execute('DELETE FROM messages WHERE id=?',(old['id'],))
                for value in generated:
                    put(con,config,stats,**value)
                con.execute('INSERT INTO source_entities VALUES(?,?) ON CONFLICT(source_key) DO UPDATE SET revision=excluded.revision',(key,revision))
            processed+=1
            if processed%1000==0 and progress:
                progress(dict(source='Zcode SQLite',parts_processed=processed,messages_added=stats.get('zcode_messages_added',0)))
        if not paused:
            with con:
                for key in set(known)-live:
                    con.execute('DELETE FROM messages WHERE source_key IN (?,?)',(key,key+':output'))
                    con.execute('DELETE FROM source_entities WHERE source_key=?',(key,))
            for t in turns.values():
                if t['status'] not in ('completed','cancelled','error'):
                    continue
                members=[m for m in messages.values() if m['session_id']==t['session_id'] and m['turn']==t['turn_id']]
                if not members:
                    continue
                key=prefix+'turn:'+t['turn_id']
                revision=sha(json.dumps(t,sort_keys=True))
                old=con.execute('SELECT revision FROM source_entities WHERE source_key=?',(key,)).fetchone()
                if old and old[0]==revision and not force:
                    continue
                with con:
                    put(con,config,stats,key,file['id'],zsid(t['session_id']),max(m['source_row'] for m in members),2**50+t['source_row'],sessions.get(t['session_id'],''),
                        t.get('completed_at') or t['started_at'],'system','turn_end',{'completed':'Конец хода','cancelled':'Ход прерван','error':'Ход завершился с ошибкой'}[t['status']],turn=t['turn_id'],channel='turn_end',ref='SQLite · turn_usage:'+t['turn_id'])
                    con.execute('INSERT INTO source_entities VALUES(?,?) ON CONFLICT(source_key) DO UPDATE SET revision=excluded.revision',(key,revision))
            with con:
                for session,turn in covered:
                    con.execute("DELETE FROM messages WHERE session_id=? AND turn_id=? AND source_key LIKE 'zcode:modelio:%'",(zsid(session),turn))
                    con.execute("DELETE FROM usage_calls WHERE session_id=? AND turn_id=? AND request_kind='modelio_fallback'",(zsid(session),turn))
        stat=path.stat()
        with con:
            con.execute('UPDATE files SET size=?,offset=?,mtime_ns=?,updated_at=? WHERE id=?',(stat.st_size,stat.st_size,stat.st_mtime_ns,stamp(datetime.now(timezone.utc).isoformat()),file['id']))
        stats['zcode_sessions']=len(sessions)
        stats['zcode_database_paused']=paused
        return sessions,covered
    finally:
        src.close()


def import_rollouts(con,config,stats,sessions,covered,deadline=None,force=False):
    paths={}
    for root in config['zcode'].get('rollout_sources',[]):
        root=Path(root)
        for p in ([root] if root.is_file() else root.rglob('model-io-sess_*.jsonl') if root.exists() else []):
            paths[str(p.resolve())]=p.resolve()
    stats['zcode_rollout_files']=len(paths)
    for path in sorted(paths.values(),key=lambda p:p.stat().st_mtime_ns,reverse=True):
        if deadline and time.monotonic()>=deadline:
            return
        stat=path.stat();file=source_file(con,path,config.get('active_source'))
        identity=f'{stat.st_dev}:{stat.st_ino}'
        offset,line=file['offset'],file['line_no']
        if offset>stat.st_size or (file['identity'] and file['identity']!=identity) or force:
            offset=line=0
        if offset==stat.st_size and file['mtime_ns']==stat.st_mtime_ns and not force:
            con.commit()
            continue
        with path.open('rb') as handle:
            handle.seek(offset)
            count=0
            while not deadline or time.monotonic()<deadline:
                start=handle.tell();raw=handle.readline(config['max_record_bytes']+1)
                if not raw:
                    break
                oversized=len(raw)>config['max_record_bytes']
                while oversized and raw and not raw.endswith(b'\n'):
                    raw=handle.readline(1024*1024)
                if not raw.endswith(b'\n'):
                    break
                offset=handle.tell();line+=1;count+=1
                if not oversized:
                    try:
                        item=json.loads(raw)
                        session=item.get('sessionId','');turn=item.get('turnId','');rid=item.get('requestId','')
                        if rid and session and (session,turn) not in covered:
                            import_io_record(con,config,stats,item,file['id'],line,start,sessions)
                    except (ValueError,TypeError,AttributeError):
                        stats['errors']+=1
                if count%100==0:
                    con.execute('UPDATE files SET offset=?,line_no=? WHERE id=?',(offset,line,file['id']))
                    con.commit()
        with con:
            con.execute('UPDATE files SET identity=?,offset=?,line_no=?,size=?,mtime_ns=?,updated_at=? WHERE id=?',
                        (identity,offset,line,stat.st_size,stat.st_mtime_ns,stamp(datetime.now(timezone.utc).isoformat()),file['id']))


def import_io_record(con,config,stats,item,file_id,line,offset,sessions):
    session,turn,rid=item['sessionId'],item.get('turnId') or item['requestId'],item['requestId']
    source=config.get('active_source') or dict(machine='local',namespace='')
    scope=source.get('namespace','')+':' if source.get('namespace') else ''
    key='zcode:modelio:request:'+scope+rid
    # One canonical response per requestId, across live files and backups.
    response=item.get('response') or {}
    revision=dict(hash=sha(json.dumps({k:response.get(k) for k in ('text','reasoningText','toolCalls','finishReason')},sort_keys=True)),
                  rank=3 if response.get('finishReason') in ('stop','completed') else 2 if response.get('text') else 1 if response.get('toolCalls') else 0,
                  completed=stamp(item.get('completedAt') or item.get('startedAt')))
    previous=con.execute('SELECT revision FROM source_entities WHERE source_key=?',(key,)).fetchone()
    if previous:
        try:old=json.loads(previous[0])
        except ValueError:old={}
        if isinstance(old,dict) and (old.get('hash')==revision['hash'] or old.get('rank',0)>revision['rank'] or
                (old.get('rank',0)==revision['rank'] and old.get('completed','')>revision['completed'])):
            return
    project=sessions.get(session,'')
    sid=scoped_session_id('zcode',session,source)
    con.execute('INSERT OR IGNORE INTO sessions(id,provider,source_id,project,started_at,machine) VALUES(?,?,?,?,?,?)',(sid,'zcode',session,project,stamp(item.get('startedAt')),source['machine']))
    con.execute("UPDATE sessions SET launch_project=? WHERE id=? AND launch_project=''",(project,sid))
    base=dict(file_id=file_id,session=sid,line=line,part=0,project=project,timestamp=item.get('completedAt') or item.get('startedAt'),turn=turn,ref='modelIO · requestId:'+rid)
    history=(item.get('request') or {}).get('messages') or []
    user=next((m for m in reversed(history) if m.get('role')=='user'),None)
    userkey='zcode:modelio:turn:'+scope+turn+':user'
    if user and not con.execute('SELECT 1 FROM messages WHERE source_key=?',(userkey,)).fetchone():
        content=user.get('content')
        text=content if isinstance(content,str) else '\n'.join(p.get('text','') for p in (content or []) if isinstance(p,dict) and p.get('type')=='text')
        put(con,config,stats,key=userkey,**dict(base,role='user',kind='text',text=text))
    if response.get('reasoningText'):
        put(con,config,stats,key=key+':reasoning',**dict(base,part=1,role='assistant',kind='reasoning',channel='analysis',text=response['reasoningText']))
    if response.get('text'):
        put(con,config,stats,key=key+':text',**dict(base,part=2,role='assistant',kind='text',channel='final' if response.get('finishReason') in ('stop','completed') else '',text=response['text']))
    for i,call in enumerate(response.get('toolCalls') or []):
        put(con,config,stats,key=key+':tool:'+str(i),**dict(base,part=3+i,role='tool',kind='tool_call',call=call.get('toolCallId') or call.get('id') or '',text=(call.get('toolName') or call.get('name') or 'tool')+'\n'+text_content(call.get('input',call.get('args')))))
    con.execute('INSERT INTO source_entities VALUES(?,?) ON CONFLICT(source_key) DO UPDATE SET revision=excluded.revision',(key,json.dumps(revision)))
    if isinstance(response.get('usage'),dict):
        from .usage import normalize,number,put_usage
        model=item.get('model') or {}
        if isinstance(model,str):model={'id':model}
        metrics=normalize('zcode',response['usage']);metrics['duration_ms']=number(item.get('durationMs'))
        put_usage(con,'zcode:modelio:usage:'+scope+rid,'zcode',source['machine'],sid,file_id,turn,item.get('startedAt'),metrics,model=response.get('modelId') or model.get('id') or model.get('modelId'),status=response.get('finishReason') or '',request_kind='modelio_fallback',revision_time=item.get('completedAt'))
    stats['zcode_fallback_requests']=stats.get('zcode_fallback_requests',0)+1


def import_zcode(con,config,stats,deadline=None,force=False,progress=None):
    if not config.get('zcode'):
        return
    path=Path(config['zcode']['database'])
    def fingerprint():
        parts=[]
        for candidate in (path,Path(str(path)+'-wal')):
            try:
                value=candidate.stat()
                # A read-only WAL connection may create an empty sidecar;
                # it carries no committed data and is equivalent to no WAL.
                parts.append(None if candidate!=path and value.st_size==0 else [value.st_size,value.st_mtime_ns,value.st_dev,value.st_ino])
            except FileNotFoundError:parts.append(None)
        return parts
    key='zcode_idle_v2:'+sha(str(path.resolve())+json.dumps(config.get('active_source',{}),sort_keys=True))
    before=fingerprint();cached=con.execute('SELECT value FROM maintenance_state WHERE key=?',(key,)).fetchone()
    cache=json.loads(cached[0]) if cached else None
    if not force and before[0] and cache and cache['fingerprint']==before:
        sessions=cache['sessions'];covered={tuple(row) for row in cache['covered']}
        stats.update(zcode_sessions=len(sessions),zcode_database_paused=False,zcode_database_unchanged=True)
    else:
        # Native SQLite may change only its WAL, without changing the main file.
        if before[0]:config.get('_changed_files',set()).add(str(path))
        sessions,covered=import_database(con,config,stats,deadline,force,progress)
        if before[0] and not stats.get('zcode_database_paused') and before==fingerprint():
            with con:con.execute('INSERT OR REPLACE INTO maintenance_state VALUES(?,?)',(key,json.dumps(dict(fingerprint=before,sessions=sessions,covered=sorted(covered)))))
    if not stats.get('zcode_database_paused'):
        import_rollouts(con,config,stats,sessions,covered,deadline,force)
