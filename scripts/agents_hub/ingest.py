import hashlib
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .db import connect, initialize
from .parser import chunk_text, parse_record
from .redact import redact
from .sources import prepare_sources,session_id as scoped_session_id,tag_file

PARSER_VERSION=4


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def index_lock(database):
    path = Path(database).with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0, 2)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        yield False
        return
    try:
        yield True
    finally:
        handle.seek(0)
        if os.name == "nt":
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprints(handle, offset, head_len=None):
    position = handle.tell()
    head_len = min(4096, offset) if head_len is None else head_len
    handle.seek(0)
    head = digest(handle.read(head_len))
    handle.seek(max(0, offset - 4096))
    tail = digest(handle.read(min(offset, 4096)))
    handle.seek(position)
    return head_len, head, tail


def normalize_time(value):
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except ValueError:
        return ""


def import_file(con, path, config, stats, deadline=None, force=False,source=None):
    source=source or dict(id='local-codex',agent='codex',machine='local',namespace='')
    stat = path.stat()
    identity = f"{stat.st_dev}:{stat.st_ino}"
    con.execute("INSERT OR IGNORE INTO files(path,parser_version) VALUES(?,?)", (str(path),PARSER_VERSION))
    con.commit()
    file = dict(con.execute("SELECT * FROM files WHERE path=?", (str(path),)).fetchone())
    tag_file(con,file['id'],source,path);con.commit()
    refresh = file["parser_version"] not in (PARSER_VERSION,-PARSER_VERSION)
    if (not force and file["parser_version"] == PARSER_VERSION and file["identity"] == identity and file["size"] == stat.st_size
            and file["mtime_ns"] == stat.st_mtime_ns and file["offset"] == stat.st_size):
        stats["unchanged_files"] += 1
        return
    with path.open("rb") as handle:
        old = fingerprints(handle, file["offset"], file["head_len"]) if file["offset"] <= stat.st_size else None
        reset = force or (bool(file["identity"]) and (
            identity != file["identity"] or stat.st_size < file["offset"]
            or old is None or old[1] != file["head_hash"] or old[2] != file["tail_hash"]))
        if reset:
            with con:
                con.execute("DELETE FROM messages WHERE file_id=?", (file["id"],))
                con.execute("DELETE FROM import_errors WHERE file_id=?", (file["id"],))
                con.execute("UPDATE files SET generation=generation+1,offset=0,line_no=0,session_id=NULL,"
                            "head_len=0,head_hash='',tail_hash='',identity='',project='' WHERE id=?", (file["id"],))
            file = dict(con.execute("SELECT * FROM files WHERE id=?", (file["id"],)).fetchone())
            stats["reset_files"] += 1
        offset, line_no = (0, 0) if refresh else (file["offset"], file["line_no"])
        session_id = file["session_id"] or scoped_session_id('codex','file:'+digest(str(path).encode()),source)
        project = file["project"]
        previous = con.execute("SELECT turn_id FROM messages WHERE file_id=? AND line_no<=? ORDER BY line_no DESC LIMIT 1", (file["id"],line_no)).fetchone()
        turn_id = "" if refresh else (file["turn_id"] or (previous[0] if previous else ""))
        with con:
            con.execute("INSERT OR IGNORE INTO sessions(id,provider,source_id,project,machine) VALUES(?,?,?,?,?)",
                        (session_id, "codex", path.stem, project,source['machine']))
        handle.seek(offset)
        pending = []
        errors = []
        lines_in_batch = 0

        def commit_batch():
            nonlocal pending, errors, lines_in_batch
            head_len, head_hash, tail_hash = fingerprints(handle, offset)
            inserted = 0
            with con:
                for metadata, message, msg_line, msg_offset in pending:
                    if metadata and metadata.get("source_id"):
                        con.execute("INSERT INTO sessions(id,provider,source_id,project,started_at,is_internal,machine) VALUES(?,?,?,?,?,?,?) "
                                    "ON CONFLICT(id) DO UPDATE SET started_at=CASE WHEN sessions.started_at='' "
                                    "THEN excluded.started_at ELSE sessions.started_at END, project=CASE WHEN "
                                    "sessions.project='' THEN excluded.project ELSE sessions.project END,is_internal=excluded.is_internal",
                                    (metadata["session_id"], "codex", metadata["source_id"], metadata["project"], metadata["started_at"],metadata['is_internal'],source['machine']))
                        con.execute('UPDATE sessions SET is_subagent=?,parent_session_id=? WHERE id=?',(metadata.get('is_subagent',0),metadata.get('parent_session_id',''),metadata['session_id']))
                        con.execute("UPDATE sessions SET launch_project=? WHERE id=? AND launch_project=''",(metadata['project'],metadata['session_id']))
                    if metadata and metadata.get("mark_final"):
                        con.execute("UPDATE messages SET channel='final' WHERE id=(SELECT id FROM messages WHERE file_id=? "
                                    "AND line_no<? AND role='assistant' AND kind='text' AND turn_id=? ORDER BY line_no DESC LIMIT 1)",
                                    (file["id"], msg_line, metadata["turn_id"]))
                    if message and message["text"]:
                        cursor = con.execute("INSERT OR IGNORE INTO messages(session_id,file_id,generation,line_no,byte_offset,"
                                             "timestamp,role,kind,channel,call_id,project,text,turn_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                             (message["session_id"], file["id"], file["generation"], msg_line, msg_offset,
                                              message["timestamp"], message["role"], message["kind"], message["channel"],
                                              message["call_id"], message["project"], message["text"], message["turn_id"]))
                        if cursor.rowcount:
                            inserted += 1
                            con.executemany("INSERT INTO chunks(message_id,ordinal,text) VALUES(?,?,?)",
                                            ((cursor.lastrowid, i, text) for i, text in enumerate(chunk_text(
                                                message["text"], config["chunk_chars"], config["chunk_overlap"]))))
                        else:
                            con.execute("UPDATE messages SET turn_id=?,kind=?,role=?,channel=CASE WHEN channel='final' THEN channel ELSE ? END "
                                        "WHERE file_id=? AND generation=? AND line_no=? AND "
                                        "(turn_id<>? OR kind<>? OR role<>? OR (channel<>? AND channel<>'final'))",
                                        (message["turn_id"],message["kind"],message['role'],message["channel"],file["id"],file["generation"],msg_line,
                                         message["turn_id"],message["kind"],message['role'],message["channel"]))
                con.executemany("INSERT OR IGNORE INTO import_errors(file_id,generation,line_no,reason,created_at) VALUES(?,?,?,?,?)",
                                ((file["id"], file["generation"], n, reason, now()) for n, reason in errors))
                con.execute("UPDATE files SET identity=?,offset=?,line_no=?,size=?,mtime_ns=?,head_len=?,head_hash=?,"
                            "tail_hash=?,session_id=?,project=?,updated_at=?,parser_version=?,turn_id=? WHERE id=?",
                            (identity, offset, line_no, stat.st_size, stat.st_mtime_ns, head_len, head_hash, tail_hash,
                             session_id, project, now(), PARSER_VERSION if (file["parser_version"]==PARSER_VERSION or offset==stat.st_size) else -PARSER_VERSION, turn_id, file["id"]))
            stats["messages_added"] += inserted
            stats["errors"] += len(errors)
            stats["lines_read"] += lines_in_batch
            pending, errors, lines_in_batch = [], [], 0

        while deadline is None or time.monotonic() < deadline:
            start = handle.tell()
            raw = handle.readline(config["max_record_bytes"] + 1)
            if not raw:
                break
            oversized = len(raw) > config["max_record_bytes"]
            if oversized and not raw.endswith(b"\n"):
                while raw and not raw.endswith(b"\n"):
                    raw = handle.readline(1024 * 1024)
            if not raw.endswith(b"\n"):
                stats["partial_files"] += 1
                break
            line_no += 1
            lines_in_batch += 1
            offset = handle.tell()
            stats["bytes_read"] += offset - start
            if oversized:
                errors.append((line_no, "record_exceeds_limit"))
            elif raw.strip():
                try:
                    record = json.loads(raw.decode("utf-8-sig"))
                    if not isinstance(record, dict):
                        raise ValueError("record is not an object")
                    metadata, message = parse_record(record)
                    if metadata:
                        project = redact(str(metadata.get("project") or project))
                        if metadata.get("turn_id"):
                            turn_id = str(metadata["turn_id"])
                        if metadata.get("source_id"):
                            source_id = str(metadata["source_id"])
                            session_id = scoped_session_id('codex',source_id,source)
                            metadata = {"session_id": session_id, "source_id": source_id, "project": project,
                                        "started_at": normalize_time(metadata.get("started_at")), 'is_internal':metadata.get('is_internal',0),
                                        'is_subagent':metadata.get('is_subagent',0),'parent_session_id':scoped_session_id('codex',metadata['parent_session_id'],source) if metadata.get('parent_session_id') else ''}
                        elif metadata.get("mark_final"):
                            metadata = {"mark_final": True, "turn_id": turn_id}
                        else:
                            metadata = None
                    if message:
                        message["session_id"] = session_id
                        message["project"] = project
                        message["text"] = redact(message["text"])
                        message["timestamp"] = normalize_time(message["timestamp"])
                        message["channel"] = str(message["channel"])
                        message["call_id"] = str(message["call_id"])
                        message["turn_id"] = turn_id
                    if metadata or message:
                        pending.append((metadata, message, line_no, start))
                except (ValueError, TypeError, AttributeError, UnicodeError, RecursionError):
                    errors.append((line_no, "invalid_json_or_record"))
            if lines_in_batch >= config["batch_lines"]:
                commit_batch()
        commit_batch()
        stats["updated_files"] += 1


def ingest(config, max_seconds=0, force=False, progress=None):
    config=dict(config,_claude_rechecks=set(),_changed_files=set())
    started = time.monotonic()
    stats = dict(files_found=0, updated_files=0, unchanged_files=0, reset_files=0,
                 partial_files=0, messages_added=0, errors=0, lines_read=0, bytes_read=0)
    deadline = started + max_seconds if max_seconds else None
    with index_lock(config["database"]) as acquired:
        if not acquired:
            return dict(status="already_running", **stats)
        initialize(config["database"])
        con = connect(config["database"])
        run_id = None
        try:
            with con:
                con.execute("UPDATE runs SET status='interrupted',finished_at=? WHERE status='running'", (now(),))
                run_id = con.execute("INSERT INTO runs(started_at,status) VALUES(?,'running')", (now(),)).lastrowid
            active_sources=prepare_sources(con,config,stats,deadline,force,progress)
            counters=('messages_added','updated_files','unchanged_files','errors')
            source_results={s['id']:dict(source=s['id'],agent=s['agent'],machine=s['machine'],**{k:0 for k in counters},elapsed_seconds=0.) for s in active_sources}
            announced=set()
            def begin_source(source):
                if source['id'] not in announced:
                    announced.add(source['id'])
                    if progress:progress(dict(source=source['id'],agent=source['agent'],machine=source['machine'],status='importing'))
                return {k:stats.get(k,0) for k in counters},time.monotonic()
            def finish_source(source,before,phase_started):
                row=source_results[source['id']]
                for key in counters:row[key]+=stats.get(key,0)-before[key]
                row['elapsed_seconds']+=time.monotonic()-phase_started
            paths = {};file_sources={}
            for source in active_sources:
                if source['agent'] not in ('codex','claude'):continue
                for value in source.get('paths',[]):
                    root=Path(value)
                    found=[root] if root.is_file() else root.rglob('*.jsonl') if root.exists() else []
                    for path in found:
                        key=str(path.resolve())
                        if key in file_sources and (file_sources[key]['agent'],file_sources[key]['machine'])!=(source['agent'],source['machine']):
                            raise ValueError('Один файл отнесен к разным агентам/ПК: '+key)
                        paths[key]=path.resolve();file_sources.setdefault(key,source)
            # Unprocessed recent files first; incomplete files then continue on later runs.
            known = {row["path"]: row for row in con.execute("SELECT path,offset,size,mtime_ns,parser_version FROM files")}
            def priority(path):
                entry=known.get(str(path))
                expected=PARSER_VERSION if file_sources[str(path)]['agent']=='codex' else 101
                tier=0 if not entry or entry['offset']!=entry['size'] else (1 if entry['parser_version']!=expected else 2)
                stat=path.stat();claude=file_sources[str(path)]['agent']=='claude'
                # Short snapshots first allow verified prefixes to extend once,
                # instead of parsing every historical copy of a long transcript.
                return tier,int(claude),stat.st_size if claude else 0,-stat.st_mtime_ns
            ordered = sorted(paths.values(), key=priority)
            stats["files_found"] = len(ordered)
            # Refresh source classification from headers without reindexing text.
            with con:
                classified=con.execute("SELECT 1 FROM maintenance_state WHERE key='source_classification_v2'").fetchone()
                if not classified:con.execute("UPDATE messages SET role='system',kind='session_context' WHERE role='user' AND "
                            "(substr(text,1,21)='<environment_context>' OR "
                            "substr(text,1,length('# AGENTS.md instructions'))='# AGENTS.md instructions')")
                for path in ordered:
                    source=file_sources[str(path)]
                    if source['agent']!='codex':continue
                    previous=known.get(str(path));current=path.stat()
                    if classified and previous and previous['size']==current.st_size and previous['mtime_ns']==current.st_mtime_ns and previous['offset']==current.st_size:continue
                    try:
                        with path.open('rb') as header:
                            first=header.readline(1024*1024)
                        if first.endswith(b'\n'):
                            metadata,_=parse_record(json.loads(first))
                            if metadata and metadata.get('source_id'):
                                con.execute('UPDATE sessions SET is_internal=?,is_subagent=?,parent_session_id=? WHERE id=?',
                                            (metadata.get('is_internal',0),metadata.get('is_subagent',0),scoped_session_id('codex',metadata['parent_session_id'],source) if metadata.get('parent_session_id') else '',scoped_session_id('codex',metadata['source_id'],source)))
                    except (OSError,ValueError,TypeError):
                        pass
                con.execute("INSERT OR IGNORE INTO maintenance_state VALUES('source_classification_v2','ready')")
            status = "completed"
            last_report = started
            for path in ordered:
                if deadline and time.monotonic() >= deadline:
                    status = "paused"
                    break
                source=file_sources[str(path)]
                before,phase_started=begin_source(source)
                try:
                    config['_claude_rechecks'].discard(str(path))
                    if source['agent']=='codex':import_file(con,path,config,stats,deadline,force,source)
                    else:
                        from .claude import import_file as import_claude
                        import_claude(con,path,source,config,stats,deadline,force)
                except OSError as exc:
                    stats["errors"] += 1
                    if progress:
                        progress({"file": str(path), "error": type(exc).__name__})
                finish_source(source,before,phase_started)
                if progress and time.monotonic() - last_report > 20:
                    with con:
                        con.execute("UPDATE runs SET stats_json=? WHERE id=?", (json.dumps(stats), run_id))
                    progress(dict(stats, elapsed_seconds=round(time.monotonic() - started, 1)))
                    last_report = time.monotonic()
            while config['_claude_rechecks'] and (not deadline or time.monotonic()<deadline):
                key=config['_claude_rechecks'].pop()
                if key in file_sources and paths[key].exists():
                    from .claude import import_file as import_claude
                    source=file_sources[key];before,phase_started=begin_source(source)
                    import_claude(con,paths[key],source,config,stats,deadline,False)
                    finish_source(source,before,phase_started)
            if deadline and time.monotonic() >= deadline:
                status = "paused"
            else:
                from .zcode import import_zcode
                for source in active_sources:
                    if source['agent']=='zcode':
                        before,phase_started=begin_source(source)
                        adapted=dict(config,zcode=dict(database=source.get('database',''),rollout_sources=source.get('paths',[])),active_source=source)
                        import_zcode(con,adapted,stats,deadline,force,progress)
                        finish_source(source,before,phase_started)
                from .usage import import_codex_usage
                if progress:progress(dict(source='Токены Codex',status='processing'))
                import_codex_usage(con,config,active_sources,stats,deadline,force,progress)
                if deadline and time.monotonic() >= deadline:
                    status='paused'
            from .claude_dedup import reconcile
            stats['claude_dedup']=reconcile(con,deadline,progress)
            # Compare persisted checkpoints, including Zcode's native database.
            # A file is counted once even when Claude snapshots are revisited.
            for row in source_results.values():
                row.update(new_files=0,changed_files=0)
            for file in con.execute('SELECT path,source_id,offset,size,mtime_ns,parser_version FROM files'):
                row=source_results.get(file['source_id'])
                if row is None:continue
                previous=known.get(file['path'])
                if previous is None:row['new_files']+=1
                elif file['path'] in config['_changed_files'] or any(previous[k]!=file[k] for k in ('offset','size','mtime_ns','parser_version')):
                    row['changed_files']+=1
            stats['source_results']=[dict(row,elapsed_seconds=round(row['elapsed_seconds'],2)) for row in source_results.values()]
            if progress:
                for row in stats['source_results']:progress(dict(row,status='imported'))
            if deadline and time.monotonic()>=deadline:status='paused'
            stats["elapsed_seconds"] = round(time.monotonic() - started, 2)
            with con:
                if status=='completed' and not stats.get('errors'):
                    con.execute("UPDATE ingest_sources SET last_success_at=? WHERE enabled=1 AND status='ok'",(now(),))
                con.execute("UPDATE runs SET finished_at=?,status=?,stats_json=? WHERE id=?",
                            (now(), status, json.dumps(stats), run_id))
            con.execute("PRAGMA wal_checkpoint(PASSIVE)")
            return dict(status=status, run_id=run_id, **stats)
        except BaseException:
            con.rollback()
            if run_id:
                with con:
                    con.execute("UPDATE runs SET status='failed',finished_at=?,stats_json=? WHERE id=?",
                                (now(), json.dumps(stats), run_id))
            raise
        finally:
            con.close()
