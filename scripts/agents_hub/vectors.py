"""Optional, local embeddings and sqlite-vec in the same database as the logs."""
import hashlib
import json
import math
import threading
import time
from pathlib import Path

from .db import connect,initialize
from .ingest import index_lock,now

MODEL='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
DIM=384
TOKENS=96
OVERLAP=16
DIRECT_LIMIT=20000
_models={}
_model_lock=threading.Lock()
_search_lock=threading.Lock()
_search_cache={}


def configure_runtime(config):
    """Persist execution settings separately from the embedding profile."""
    options=dict(config.get('vectors',{}))
    device=options.get('device','cpu')
    if device not in ('cpu','cuda'):raise ValueError('vectors.device must be cpu or cuda')
    threads=max(1,int(options.get('threads',1 if device=='cuda' else 2)))
    batch_size=max(1,min(256,int(options.get('batch_size',32))))
    runtime=dict(device=device,threads=threads,batch_size=batch_size)
    con=connect(config['database'])
    try:
        with con:
            con.execute('CREATE TABLE IF NOT EXISTS semantic_profile(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            con.execute("INSERT OR REPLACE INTO semantic_profile VALUES('runtime',?)",(json.dumps(runtime,sort_keys=True),))
    finally:con.close()
    return runtime


def runtime_for(database):
    con=connect(database,readonly=True)
    try:
        exists=con.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_profile'").fetchone()
        row=con.execute("SELECT value FROM semantic_profile WHERE key='runtime'").fetchone() if exists else None
        return json.loads(row[0]) if row else dict(device='cpu',threads=2,batch_size=32)
    finally:con.close()

SCHEMA='''
CREATE TABLE IF NOT EXISTS semantic_profile(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS semantic_messages(message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,signature TEXT NOT NULL,units INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS semantic_completed_ai AFTER INSERT ON semantic_messages BEGIN DELETE FROM semantic_pending WHERE message_id=new.message_id; END;
CREATE TRIGGER IF NOT EXISTS semantic_completed_ad AFTER DELETE ON semantic_messages BEGIN
 INSERT OR IGNORE INTO semantic_pending SELECT m.id FROM messages m WHERE m.id=old.message_id AND m.role IN ('user','assistant','tool') AND m.kind<>'session_context' AND NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id) AND EXISTS(SELECT 1 FROM sessions s WHERE s.id=m.session_id AND s.is_internal=0);
END;
CREATE TABLE IF NOT EXISTS semantic_work(message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,signature TEXT NOT NULL,next_ordinal INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS messages_vector_role_date ON messages(role,timestamp DESC,id DESC);
CREATE INDEX IF NOT EXISTS messages_vector_kind_date ON messages(role,kind,timestamp DESC,id DESC);
CREATE INDEX IF NOT EXISTS messages_vector_final_date ON messages(role,kind,channel,timestamp DESC,id DESC);
CREATE TABLE IF NOT EXISTS semantic_units(id INTEGER PRIMARY KEY,message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,ordinal INTEGER NOT NULL,text TEXT NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,UNIQUE(message_id,ordinal));
CREATE VIRTUAL TABLE IF NOT EXISTS message_vectors USING vec0(embedding float[384] distance_metric=cosine);
CREATE TRIGGER IF NOT EXISTS semantic_units_ad AFTER DELETE ON semantic_units BEGIN DELETE FROM message_vectors WHERE rowid=old.id; END;
CREATE TRIGGER IF NOT EXISTS semantic_text_au AFTER UPDATE OF text,role,kind ON messages WHEN old.text<>new.text OR old.role<>new.role OR old.kind<>new.kind BEGIN
 DELETE FROM semantic_units WHERE message_id=old.id;
 DELETE FROM semantic_messages WHERE message_id=old.id;
 DELETE FROM semantic_work WHERE message_id=old.id;
END;
'''


def model_for(database):
    cache=Path(database).resolve().parent/'models'
    runtime=runtime_for(database)
    cache_key=(str(cache),runtime['device'],runtime['threads'])
    with _model_lock:
        if cache_key not in _models:
            from fastembed import TextEmbedding
            from tokenizers import Tokenizer
            import onnxruntime as ort
            provider='CUDAExecutionProvider' if runtime['device']=='cuda' else 'CPUExecutionProvider'
            if provider not in ort.get_available_providers():
                raise RuntimeError('GPU CUDA недоступна. Используй .venv-gpu или явно выбери vectors.device=cpu.')
            if runtime['device']=='cuda':ort.preload_dlls(directory='')
            model=TextEmbedding(MODEL,cache_dir=str(cache),threads=runtime['threads'],providers=[provider],local_files_only=True)
            if provider not in model.model.model.get_providers():
                raise RuntimeError('Модель не запустилась на CUDA; автоматический переход на CPU отключён.')
            tokenizer=Tokenizer.from_str(model.model.tokenizer.to_str())
            tokenizer.no_truncation();tokenizer.no_padding()
            artifact=Path(model.model._model_dir)/model.model.model_description.model_file
            digest=hashlib.sha256()
            with artifact.open('rb') as f:
                while block:=f.read(1024*1024):digest.update(block)
            profile=json.dumps(dict(model=MODEL,artifact_sha256=digest.hexdigest(),tokenizer_sha256=hashlib.sha256(tokenizer.to_str().encode()).hexdigest(),dimensions=DIM,tokens=TOKENS,overlap=OVERLAP,metric='cosine',normalization='l2',version=1),sort_keys=True)
            _models[cache_key]=(model,tokenizer,profile)
        return _models[cache_key]


def units_for(text,tokenizer):
    encoding=tokenizer.encode(text,add_special_tokens=False)
    offsets=encoding.offsets
    for i in range(0,len(offsets),TOKENS-OVERLAP):
        window=offsets[i:i+TOKENS]
        start=window[0][0];end=window[-1][1]
        if end>start:
            yield text[start:end],start,end
        if i+TOKENS>=len(offsets):break


def packed(vector):
    import sqlite_vec
    values=[float(v) for v in vector]
    norm=math.sqrt(sum(v*v for v in values)) or 1
    return sqlite_vec.serialize_float32([v/norm for v in values])


def eligible(alias='m'):
    return f"({alias}.role IN ('user','assistant','tool') AND {alias}.kind<>'session_context' AND NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id={alias}.id) AND EXISTS(SELECT 1 FROM sessions s WHERE s.id={alias}.session_id AND s.is_internal=0))"


def vector_status(con):
    exists=con.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_messages'").fetchone()
    indexed=con.execute('SELECT count(*) FROM messages m INDEXED BY messages_statistics CROSS JOIN semantic_messages v WHERE v.message_id=m.id AND '+eligible()).fetchone()[0] if exists else 0
    count=con.execute('SELECT count(*) FROM messages m INDEXED BY messages_statistics WHERE '+eligible()).fetchone()[0]
    units=con.execute('SELECT count(*) FROM semantic_units').fetchone()[0] if exists else 0
    settings=con.execute("SELECT value FROM semantic_profile WHERE key='runtime'").fetchone() if exists else None
    runtime=json.loads(settings[0]) if settings else dict(device='cpu')
    return dict(ready=bool(units),model=MODEL,device=runtime['device'],indexed_messages=indexed,eligible_messages=count,units=units)


def index_vectors(config,max_seconds=240,progress=None):
    started=time.monotonic();deadline=started+max_seconds if max_seconds else None
    with index_lock(config['database']) as acquired:
        if not acquired:return dict(status='already_running')
        initialize(config['database'])
        runtime=configure_runtime(config)
        con=connect(config['database'])
        try:
            trigger=con.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='semantic_text_au'").fetchone()
            if trigger and 'semantic_work' not in trigger[0]:
                with con:con.execute('DROP TRIGGER semantic_text_au')
            con.executescript(SCHEMA)
            from .vector_index import ensure,backfill
            ensure(con)
            with con:
                con.execute('DELETE FROM semantic_pending WHERE message_id IN (SELECT q.message_id FROM semantic_pending q JOIN semantic_messages v ON v.message_id=q.message_id)')
                con.execute('DELETE FROM semantic_pending WHERE message_id IN (SELECT q.message_id FROM semantic_pending q CROSS JOIN messages m WHERE m.id=q.message_id AND NOT '+eligible()+')')
            pending=con.execute('SELECT count(*) FROM semantic_pending').fetchone()[0]
            # Existing embeddings are copied once, without loading the model.
            backfill(con,min(deadline,time.monotonic()+20) if deadline else None,progress)
            if not pending:
                return dict(status='completed',idle=True,messages_added=0,units_added=0,device=runtime['device'],elapsed_seconds=round(time.monotonic()-started,2))
            model_started=time.monotonic()
            model,tokenizer,profile=model_for(config['database'])
            model_seconds=time.monotonic()-model_started
            session=getattr(getattr(model,'model',None),'model',None)
            execution_providers=session.get_providers() if session is not None else []
            row=con.execute("SELECT value FROM semantic_profile WHERE key='profile'").fetchone()
            if row and row[0]!=profile:
                raise ValueError('Профиль модели изменился. Нужна отдельная перестройка векторного индекса.')
            with con:con.execute("INSERT OR IGNORE INTO semantic_profile VALUES('profile',?)",(profile,))
            indexed=unit_count=0
            machine_results={}
            embedding_seconds=database_seconds=selection_seconds=0.
            last_report=started
            # Useful answers first, followed by questions, intermediate text,
            # thoughts and tools. Every source text is still covered in full.
            stages=[("m.role='assistant' AND m.kind='text' AND m.channel='final'",'messages_vector_final_date'),
                    ("m.role='user'",'messages_vector_role_date'),
                    ("m.role='assistant' AND m.kind='text' AND m.channel<>'final'",'messages_vector_kind_date'),
                    ("m.role='assistant' AND m.kind='reasoning'",'messages_vector_kind_date'),
                    ("m.role='tool'",'messages_vector_role_date')]
            stage=0;stage_cursor=None
            while stage<len(stages) and (not deadline or time.monotonic()<deadline):
                selection_started=time.monotonic()
                condition,queue_index=stages[stage]
                cursor_where=' AND (m.timestamp,m.id)<(?,?)' if stage_cursor else ''
                source=('messages m INDEXED BY '+queue_index+' JOIN semantic_pending q ON q.message_id=m.id') if pending>2048 else 'semantic_pending q CROSS JOIN messages m ON m.id=q.message_id'
                rows=con.execute('SELECT m.id,m.text,m.timestamp,(SELECT machine FROM files f WHERE f.id=m.file_id) AS machine FROM '+source+' WHERE '+eligible()+' AND '+condition+cursor_where+' ORDER BY m.timestamp DESC,m.id DESC LIMIT 64',stage_cursor or ()).fetchall()
                if not rows:
                    selection_seconds+=time.monotonic()-selection_started
                    stage+=1;stage_cursor=None;continue
                stage_cursor=(rows[-1]['timestamp'],rows[-1]['id'])
                plans=[]
                timestamps={row['id']:row['timestamp'] for row in rows}
                machines={row['id']:row['machine'] for row in rows}
                for row in rows:
                    machine_result=machine_results.setdefault(row['machine'],dict(machine=row['machine'],messages_added=0,units_added=0))
                    pieces=list(units_for(row['text'],tokenizer))
                    signature=hashlib.sha256(row['text'].encode()).hexdigest()
                    work=con.execute('SELECT * FROM semantic_work WHERE message_id=?',(row['id'],)).fetchone()
                    start=work['next_ordinal'] if work and work['signature']==signature else 0
                    with con:
                        if not work or work['signature']!=signature:
                            con.execute('DELETE FROM semantic_units WHERE message_id=?',(row['id'],))
                            con.execute('INSERT OR REPLACE INTO semantic_work VALUES(?,?,0)',(row['id'],signature))
                        if not pieces:
                            con.execute('INSERT INTO semantic_messages VALUES(?,?,0)',(row['id'],signature))
                            con.execute('DELETE FROM semantic_work WHERE message_id=?',(row['id'],))
                            indexed+=1
                            machine_result['messages_added']+=1
                    plans.extend((row['id'],ordinal,piece,len(pieces),signature) for ordinal,piece in enumerate(pieces[start:],start))
                selection_seconds+=time.monotonic()-selection_started
                for start in range(0,len(plans),runtime['batch_size']):
                    if deadline and time.monotonic()>=deadline:break
                    batch=plans[start:start+runtime['batch_size']]
                    embedding_started=time.monotonic()
                    embeddings=[packed(v) for v in model.embed([p[2][0] for p in batch],batch_size=runtime['batch_size'])]
                    embedding_seconds+=time.monotonic()-embedding_started
                    database_started=time.monotonic()
                    with con:
                        for plan,embedding in zip(batch,embeddings):
                            message_id,ordinal,piece,total,signature=plan
                            text,a,b=piece
                            unit_id=con.execute('INSERT INTO semantic_units(message_id,ordinal,text,start,end) VALUES(?,?,?,?,?)',(message_id,ordinal,text,a,b)).lastrowid
                            con.execute('INSERT INTO message_vectors(rowid,embedding) VALUES(?,?)',(unit_id,embedding))
                            stamp=timestamps[message_id]
                            con.execute('INSERT INTO message_vectors_date(rowid,day,stamp,embedding) VALUES(?,?,?,?)',(unit_id,stamp[:10],stamp,embedding))
                            con.execute('UPDATE semantic_work SET next_ordinal=? WHERE message_id=?',(ordinal+1,message_id))
                            if ordinal+1==total:
                                con.execute('INSERT INTO semantic_messages VALUES(?,?,?)',(message_id,signature,total))
                                con.execute('DELETE FROM semantic_work WHERE message_id=?',(message_id,))
                                indexed+=1
                    # Attribute only committed work; keep shared GPU batches intact.
                    for plan in batch:
                        message_id,ordinal,piece,total,signature=plan
                        machine_result=machine_results[machines[message_id]]
                        machine_result['units_added']+=1
                        if ordinal+1==total:machine_result['messages_added']+=1
                    database_seconds+=time.monotonic()-database_started
                    unit_count+=len(batch)
                    if progress and time.monotonic()-last_report>=10:
                        progress(dict(source='Локальные векторы',messages_added=indexed,units_added=unit_count,elapsed_seconds=round(time.monotonic()-started,1)))
                        last_report=time.monotonic()
            coverage_started=time.monotonic()
            coverage=vector_status(con)
            coverage_seconds=time.monotonic()-coverage_started
            return dict(status='completed' if coverage['indexed_messages']==coverage['eligible_messages'] else 'paused',messages_added=indexed,units_added=unit_count,machine_results=list(machine_results.values()),elapsed_seconds=round(time.monotonic()-started,1),embedding_seconds=round(embedding_seconds,2),database_seconds=round(database_seconds,2),selection_seconds=round(selection_seconds,2),model_seconds=round(model_seconds,2),coverage_seconds=round(coverage_seconds,2),execution_providers=execution_providers,**coverage)
        finally:con.close()


def semantic_search(database,query,where,params,limit=300,control=None,since='',until=''):
    # A page is a slice of the same candidate snapshot, not another full scan.
    # Bound memory and lifetime; database/WAL changes invalidate the snapshot.
    while not _search_lock.acquire(timeout=.1):
        if control:control.check()
    try:
        if control:control.check()
        path=Path(database).resolve()
        def signature(p):
            try:
                s=p.stat();return (s.st_size,s.st_mtime_ns)
            except FileNotFoundError:return None
        key=(str(path),signature(path),signature(Path(str(path)+'-wal')),query,where,tuple(params),limit,since,until)
        stamp=time.monotonic()
        cached=_search_cache.get(key)
        if cached and stamp-cached[0]<30:
            return [dict(r) for r in cached[1]]
        result=_semantic_search(database,query,where,params,limit,control,since,until)
        if len(_search_cache)>=4:_search_cache.pop(next(iter(_search_cache)))
        _search_cache[key]=(time.monotonic(),result)
        return [dict(r) for r in result]
    finally:_search_lock.release()


def _semantic_search(database,query,where,params,limit=300,control=None,since='',until=''):
    con=connect(database,readonly=True)
    started=time.monotonic()
    con.set_progress_handler(lambda:int(time.monotonic()-started>30 or (control and control.interrupted())),10000)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_profile'").fetchone():
            raise ValueError('Векторный индекс ещё не создан. Запусти команду vectors.')
        # A selective filter is cheaper to score directly than any full KNN
        # scan. Resolve canonical messages first, then touch only their vectors.
        selected=[r[0] for r in con.execute('''SELECT su.id FROM (
            SELECT DISTINCT COALESCE(d.canonical_id,m.id) AS id
            FROM messages m LEFT JOIN claude_message_duplicates d ON d.message_id=m.id
            WHERE 1=1 '''+where+'''
            ) wanted CROSS JOIN semantic_units su WHERE su.message_id=wanted.id LIMIT ?''',params+[DIRECT_LIMIT+1])]
        if not selected:return []
        direct=len(selected)<=DIRECT_LIMIT
        if control: control.check()
        model,tokenizer,profile=model_for(database)
        if control: control.check()
        stored=con.execute("SELECT value FROM semantic_profile WHERE key='profile'").fetchone()
        if not stored or stored[0]!=profile:
            raise ValueError('Векторный индекс и модель имеют разные профили.')
        # Embed every token window of the query as well; long queries are never
        # silently cut to the model's first 128 tokens.
        texts=[p[0] for p in units_for(query,tokenizer)]
        encoded=list(model.embed(texts))
        if control: control.check()
        # Model loading has its own cost; the SQL budget starts after inference.
        started=time.monotonic()
        candidates={}
        dated=con.execute("SELECT 1 FROM semantic_profile WHERE key='date_index_ready'").fetchone()
        vector_table='message_vectors_date' if dated else 'message_vectors'
        date_sql='';date_params=[]
        if dated:
            for bound,operator in ((since,'>='),(until,'<')):
                if bound:
                    # The final stamp comparison handles partial boundary days.
                    date_sql+=' AND v.day '+('>=' if operator=='>=' else '<=')+' ? AND v.stamp '+operator+' ?'
                    date_params.extend([bound[:10],bound])
        for vector in encoded:
            if control: control.check()
            if direct:
                scores=[]
                for offset in range(0,len(selected),500):
                    if control:control.check()
                    ids=selected[offset:offset+500]
                    scores.extend(con.execute('''SELECT u.id,u.message_id,u.text,
                        vec_distance_cosine(v.embedding,?) AS distance
                        FROM semantic_units u CROSS JOIN message_vectors v
                        WHERE u.id IN ('''+','.join('?' for _ in ids)+''') AND v.rowid=u.id''',[packed(vector)]+ids))
                for r in sorted(scores,key=lambda r:r['distance'])[:min(max(100,limit*4),4096)]:
                    old=candidates.get(r['message_id'])
                    if old is None or r['distance']<old['distance']:
                        candidates[r['message_id']]=dict(distance=r['distance'],snippet=r['text'])
                continue
            if dated and (since or until):
                # Filter messages once, deduplicate their canonical IDs before
                # expanding token windows, and prune vector partitions by date.
                rows=con.execute('''SELECT v.rowid,v.distance,u.message_id,u.text
                    FROM message_vectors_date v JOIN semantic_units u ON u.id=v.rowid
                    WHERE v.embedding MATCH ? AND k=? '''+date_sql+''' AND v.rowid IN (
                      SELECT su.id FROM (
                        SELECT DISTINCT COALESCE(d.canonical_id,m.id) AS id
                        FROM messages m LEFT JOIN claude_message_duplicates d ON d.message_id=m.id
                        WHERE 1=1 '''+where+'''
                      ) wanted CROSS JOIN semantic_units su WHERE su.message_id=wanted.id
                    ) ORDER BY v.distance''',[packed(vector),min(max(100,limit*4),4096)]+date_params+params)
                for r in rows:
                    old=candidates.get(r['message_id'])
                    if old is None or r['distance']<old['distance']:
                        candidates[r['message_id']]=dict(distance=r['distance'],snippet=r['text'])
                continue
            # Start with nearest neighbours, then apply message filters to this
            # small set. Building an IN set of every eligible token window was
            # scanning millions of rows before the distance search even began.
            nearest=list(con.execute('SELECT rowid,distance FROM message_vectors WHERE embedding MATCH ? AND k=? ORDER BY distance',
                                     [packed(vector),4096]))
            distances={r['rowid']:r['distance'] for r in nearest}
            fast=[]
            ids=list(distances)
            for start in range(0,len(ids),500):
                if control: control.check()
                batch=ids[start:start+500]
                fast.extend(dict(r,distance=distances[r['id']]) for r in con.execute('''SELECT u.id,u.message_id,u.text
                    FROM semantic_units u WHERE u.id IN ('''+','.join('?' for _ in batch)+''') AND (
                    EXISTS(SELECT 1 FROM messages m WHERE m.id=u.message_id '''+where+''') OR
                    EXISTS(SELECT 1 FROM claude_message_duplicates d JOIN messages m ON m.id=d.message_id WHERE d.canonical_id=u.message_id '''+where+'''))''',batch+params+params))
            if len({r['message_id'] for r in fast})>=limit or len(nearest)<4096:
                rows=sorted(fast,key=lambda r:r['distance'])
            else:
                # Restrictive project/date filters may require neighbours outside
                # the global candidate set. Keep the exact filtered fallback.
                rows=con.execute('''SELECT v.rowid,v.distance,u.message_id,u.text
                FROM message_vectors v JOIN semantic_units u ON u.id=v.rowid
                WHERE v.embedding MATCH ? AND k=? AND v.rowid IN
                (SELECT su.id FROM semantic_units su JOIN messages m ON m.id=su.message_id WHERE 1=1 '''+where+'''
                 UNION SELECT su.id FROM semantic_units su JOIN claude_message_duplicates d ON d.canonical_id=su.message_id JOIN messages m ON m.id=d.message_id WHERE 1=1 '''+where+''') ORDER BY v.distance''',
                    [packed(vector),min(max(100,limit*4),4096)]+params+params)
            for r in rows:
                old=candidates.get(r['message_id'])
                if old is None or r['distance']<old['distance']:
                    candidates[r['message_id']]=dict(distance=r['distance'],snippet=r['text'])
        result=[];seen=set()
        for message_id,extra in sorted(candidates.items(),key=lambda x:(x[1]['distance'],x[0]))[:limit]:
            duplicate=con.execute('SELECT canonical_id FROM claude_message_duplicates WHERE message_id=?',(message_id,)).fetchone()
            canonical=duplicate[0] if duplicate else message_id
            if canonical in seen:continue
            row=con.execute("SELECT m.id,m.session_id,m.project,m.timestamp,m.role,m.kind,m.channel,m.call_id,m.turn_id,m.line_no,m.byte_offset,m.source_ref,COALESCE(NULLIF(f.origin_path,''),f.path) AS path,f.machine,length(m.text) AS text_length,s.provider AS agent FROM (SELECT ? AS id UNION SELECT message_id FROM claude_message_duplicates WHERE canonical_id=?) wanted CROSS JOIN messages m JOIN files f ON f.id=m.file_id JOIN sessions s ON s.id=m.session_id WHERE m.id=wanted.id "+where+" ORDER BY (m.id=?) DESC,m.id LIMIT 1",[canonical,canonical]+params+[canonical]).fetchone()
            if row is None:continue
            seen.add(canonical)
            result.append(dict(row,**extra))
        return result
    except Exception:
        if control: control.check()
        raise
    finally:con.close()
