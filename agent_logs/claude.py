"""Canonical Claude Code transcript blocks and per-response usage."""
import hashlib,json,time
from pathlib import PureWindowsPath

from .ingest import fingerprints,now
from .parser import text_content
from .redact import redact
from .sources import origin,session_id,tag_file
from .usage import count,normalize,number,put_usage
from .zcode import put,stamp

VERSION=101


def entry_session(entry,path,source):
    raw=entry.get('sessionId') or entry.get('session_id')
    if not raw:return None
    original=PureWindowsPath(origin(path,source))
    side=entry.get('isSidechain') or original.parent.name=='subagents'
    raw_id=str(raw)+(':agent:'+str(entry.get('agentId') or original.stem) if side else '')
    return raw_id,session_id('claude',raw_id,source)


def import_file(con,path,source,config,stats,deadline=None,force=False):
    stat=path.stat();identity=f'{stat.st_dev}:{stat.st_ino}'
    con.execute('INSERT OR IGNORE INTO files(path,parser_version) VALUES(?,?)',(str(path),VERSION))
    file=dict(con.execute('SELECT * FROM files WHERE path=?',(str(path),)).fetchone())
    tag_file(con,file['id'],source,path);con.commit()
    if not force and file['identity']==identity and file['mtime_ns']==stat.st_mtime_ns and file['offset']==stat.st_size and file['parser_version']==VERSION:
        stats['unchanged_files']+=1;return
    with path.open('rb') as handle:
        old=fingerprints(handle,file['offset'],file['head_len']) if file['offset']<=stat.st_size else None
        reset=force or file['parser_version']!=VERSION or (file['identity'] and (identity!=file['identity'] or old is None or old[1]!=file['head_hash'] or old[2]!=file['tail_hash']))
        if reset:
            with con:
                affected=[r[0] for r in con.execute('WITH RECURSIVE affected(id) AS (SELECT ? UNION SELECT a.file_id FROM affected x JOIN claude_snapshots s ON s.file_id=x.id JOIN claude_snapshot_aliases a ON a.namespace=s.namespace AND a.digest=s.digest) SELECT id FROM affected',(file['id'],))]
                for affected_id in affected:
                    if affected_id!=file['id']:
                        con.execute("UPDATE files SET offset=0,line_no=0,identity='',head_len=0,head_hash='',tail_hash='',context_json='{}' WHERE id=?",(affected_id,))
                        row=con.execute('SELECT path FROM files WHERE id=?',(affected_id,)).fetchone()
                        config.setdefault('_claude_rechecks',set()).add(row['path'])
                    con.execute('DELETE FROM claude_snapshot_aliases WHERE file_id=?',(affected_id,))
                    con.execute('DELETE FROM claude_snapshots WHERE file_id=?',(affected_id,))
                con.execute('DELETE FROM messages WHERE file_id=?',(file['id'],));con.execute('DELETE FROM usage_calls WHERE file_id=?',(file['id'],))
                con.execute("UPDATE files SET generation=generation+1,offset=0,line_no=0,context_json='{}',head_len=0,head_hash='',tail_hash='' WHERE id=?",(file['id'],))
            file=dict(con.execute('SELECT * FROM files WHERE id=?',(file['id'],)).fetchone());stats['reset_files']+=1
        content_hash=None;matched=None;candidates=[]
        if not force:
            if file['offset']==0:
                handle.seek(0)
                for _ in range(100):
                    raw=handle.readline(1024*1024)
                    if not raw or not raw.endswith(b'\n'):break
                    try:sid=entry_session(json.loads(raw),path,source)
                    except (ValueError,TypeError,AttributeError):continue
                    if sid:
                        candidates=con.execute('SELECT s.* FROM claude_snapshots s JOIN files f ON f.id=s.file_id AND f.generation=s.generation WHERE s.namespace=? AND s.size<=? AND json_extract(s.context_json,\'$.session\')=? ORDER BY s.size DESC LIMIT 16',(source.get('namespace',''),stat.st_size,sid[1])).fetchall();break
            h=hashlib.sha256();handle.seek(0)
            for boundary in sorted({stat.st_size}|{s['size'] for s in candidates}):
                while handle.tell()<boundary:
                    block=handle.read(min(8*1024*1024,boundary-handle.tell()))
                    if not block:break
                    h.update(block)
                    if deadline and time.monotonic()>=deadline:return
                for snapshot in candidates:
                    if snapshot['size']==boundary and snapshot['digest']==h.hexdigest():matched=snapshot
            content_hash=h.hexdigest()
        offset,line=file['offset'],file['line_no'];state=json.loads(file['context_json']);handle.seek(offset);batch=0
        def checkpoint():
            length,head,tail=fingerprints(handle,offset)
            con.execute('UPDATE files SET identity=?,offset=?,line_no=?,size=?,mtime_ns=?,head_len=?,head_hash=?,tail_hash=?,session_id=?,project=?,updated_at=?,parser_version=?,turn_id=?,context_json=? WHERE id=?',
                        (identity,offset,line,stat.st_size,stat.st_mtime_ns,length,head,tail,state.get('session'),state.get('project',''),now(),VERSION,state.get('turn',''),json.dumps(state),file['id']))
            con.commit()
        if content_hash and offset==0:
            snapshot=matched or con.execute('SELECT s.* FROM claude_snapshots s JOIN files f ON f.id=s.file_id AND f.generation=s.generation WHERE s.namespace=? AND s.digest=?',(source.get('namespace',''),content_hash)).fetchone()
            if snapshot and snapshot['file_id']!=file['id']:
                offset=snapshot['size'];line=snapshot['line_no'];state=json.loads(snapshot['context_json']);checkpoint();handle.seek(offset)
                with con:con.execute('INSERT OR REPLACE INTO claude_snapshot_aliases VALUES(?,?,?)',(file['id'],source.get('namespace',''),snapshot['digest']))
                stats['claude_reused_bytes']=stats.get('claude_reused_bytes',0)+offset
                if offset==stat.st_size:
                    stats['claude_duplicate_files']=stats.get('claude_duplicate_files',0)+1
                    stats['updated_files']+=1;return
        while not deadline or time.monotonic()<deadline:
            start=handle.tell();raw=handle.readline(config['max_record_bytes']+1)
            if not raw:break
            oversized=len(raw)>config['max_record_bytes']
            while oversized and raw and not raw.endswith(b'\n'):raw=handle.readline(1024*1024)
            if not raw.endswith(b'\n'):stats['partial_files']+=1;break
            offset=handle.tell();line+=1;batch+=1
            stats['lines_read']+=1;stats['bytes_read']+=offset-start
            if not oversized:
                try:parse_entry(con,json.loads(raw),path,source,config,stats,file,line,state)
                except (ValueError,TypeError,AttributeError,UnicodeError):
                    con.execute('INSERT OR IGNORE INTO import_errors(file_id,generation,line_no,reason,created_at) VALUES(?,?,?,?,?)',(file['id'],file['generation'],line,'invalid_claude_record',now()));stats['errors']+=1
            else:stats['errors']+=1
            if batch>=config['batch_lines']:checkpoint();batch=0
        checkpoint();stats['updated_files']+=1
        if content_hash and offset==stat.st_size:
            with con:con.execute('INSERT OR IGNORE INTO claude_snapshots VALUES(?,?,?,?,?,?,?)',(source.get('namespace',''),content_hash,file['id'],file['generation'],stat.st_size,line,json.dumps(state)))


def parse_entry(con,entry,path,source,config,stats,file,line,state):
    kind=entry.get('type');identity=entry_session(entry,path,source)
    if not identity:return
    raw_id,sid=identity
    project=redact(entry.get('cwd') or state.get('project',''))
    timestamp=entry.get('timestamp') or state.get('timestamp','')
    con.execute('INSERT INTO sessions(id,provider,source_id,project,started_at,machine) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET project=CASE WHEN excluded.project<>\'\' THEN excluded.project ELSE sessions.project END,started_at=CASE WHEN sessions.started_at=\'\' THEN excluded.started_at ELSE sessions.started_at END',
                (sid,'claude',raw_id,project,stamp(timestamp),source['machine']))
    if ':agent:' in raw_id:
        con.execute('UPDATE sessions SET is_subagent=1,parent_session_id=? WHERE id=?',(sid.split(':agent:',1)[0],sid))
    state.update(session=sid,project=project,timestamp=timestamp)
    con.execute("UPDATE sessions SET launch_project=? WHERE id=? AND launch_project=''",(project,sid))
    prefix=sid+':'
    message=entry.get('message') or {};content=message.get('content',[])
    if isinstance(content,str):content=[dict(type='text',text=content)]
    if not isinstance(content,list):return
    if kind=='user' and not entry.get('isMeta') and not entry.get('isCompactSummary') and any(b.get('type')=='text' for b in content if isinstance(b,dict)) and not any(b.get('type')=='tool_result' for b in content if isinstance(b,dict)):
        state['turn']=str(entry.get('uuid') or f'line:{line}')
    turn=state.get('turn','');uuid=str(entry.get('uuid') or 'line:'+str(line))
    api_id=message.get('id')
    root_key=prefix+('response:'+str(api_id)+':block:'+str(entry.get('apiBlockIndex',0)) if kind=='assistant' and api_id else 'event:'+uuid)
    base=dict(file_id=file['id'],session=sid,line=line,project=project,timestamp=timestamp,turn=turn,
              engine='claude',generation=file['generation'],ref='Claude JSONL · строка '+str(line))
    if kind in ('user','assistant'):
        for i,block in enumerate(content):
            if not isinstance(block,dict):continue
            block_type=block.get('type');values=None
            if block_type=='text':
                system=kind=='user' and (entry.get('isMeta') or entry.get('isCompactSummary'))
                values=dict(role='system' if system else 'user' if kind=='user' else 'assistant',kind='session_context' if system else 'text',text=block.get('text',''),channel='final' if kind=='assistant' and message.get('stop_reason')=='end_turn' else '')
            elif block_type=='thinking':values=dict(role='assistant',kind='reasoning',channel='analysis',text=block.get('thinking',''))
            elif block_type=='tool_use':values=dict(role='tool',kind='tool_call',call=block.get('id',''),text=(block.get('name') or 'tool')+'\n'+text_content(block.get('input')))
            elif block_type=='tool_result':values=dict(role='tool',kind='tool_output',call=block.get('tool_use_id',''),text=text_content(block.get('content')))
            if values:put(con,config,stats,key=root_key+':'+str(i)+':'+str(block_type),part=i,**base,**values)
        usage=message.get('usage')
        if kind=='assistant' and isinstance(usage,dict) and message.get('model')!='<synthetic>':
            key='claude:usage:'+source.get('namespace','')+':'+str(api_id or uuid)
            put_usage(con,key,'claude',source['machine'],sid,file['id'],turn,timestamp,normalize('claude',usage),model=message.get('model'),provider='anthropic-compatible',
                      status=message.get('stop_reason') or '',effort=str(entry.get('effort') or entry.get('perTurnEffort') or ''),speed=str(usage.get('speed') or ''),
                      details={k:usage[k] for k in ('service_tier','inference_geo') if isinstance(usage.get(k),str)})
        if kind=='assistant' and message.get('stop_reason')=='end_turn':
            if api_id:
                start=prefix+'response:'+str(api_id)+':'
                con.execute("UPDATE messages INDEXED BY messages_source_key SET channel='final' WHERE source_key>=? AND source_key<? AND role='assistant' AND kind='text'",(start,start[:-1]+';'))
            put(con,config,stats,key=prefix+'turn:'+str(turn or api_id or uuid)+':end',part=2**50,**base,role='system',kind='turn_end',channel='turn_end',text='Конец хода')
    elif kind=='system' and entry.get('subtype')=='turn_duration':
        con.execute("UPDATE messages SET channel='final' WHERE id=(SELECT id FROM messages WHERE session_id=? AND turn_id=? AND role='assistant' AND kind='text' ORDER BY line_no DESC,part DESC LIMIT 1)",(sid,turn))
        put(con,config,stats,key=prefix+'turn:'+str(turn or uuid)+':end',part=2**50,**base,role='system',kind='turn_end',channel='turn_end',text='Конец хода')
    elif kind=='cost-state':
        fields=('reported_cost_usd','api_duration_ms','api_no_retries_ms','tool_duration_ms','total_duration_ms','lines_added','lines_removed','unknown_model_cost')
        values=(number(entry.get('totalCostUSD')),number(entry.get('totalAPIDuration')),number(entry.get('totalAPIDurationWithoutRetries')),number(entry.get('totalToolDuration')),number(entry.get('totalDuration')),count(entry.get('totalLinesAdded')),count(entry.get('totalLinesRemoved')),int(bool(entry.get('hasUnknownModelCost'))))
        con.execute('INSERT INTO usage_session_states(session_id,agent,machine,observed_at,'+','.join(fields)+') VALUES('+','.join('?' for _ in range(12))+') ON CONFLICT(session_id) DO UPDATE SET observed_at=excluded.observed_at,'+','.join(k+'=excluded.'+k for k in fields)+' WHERE excluded.observed_at>=usage_session_states.observed_at',
                    (sid,'claude',source['machine'],stamp(timestamp),*values))
