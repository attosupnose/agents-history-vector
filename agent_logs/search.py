import json
import re
import time

from .db import connect
from .ingest import normalize_time

MARK_START = "\ue000"
MARK_END = "\ue001"


def filters(project="", since="", until="", role="", projects=None, exclude_projects=None, categories=None, context_mode=False, include_internal=True, engines=None,machines=None,authors=None,include_subagents=True,session_id='',exclude_sessions=None):
    clauses, args = [], []
    if since or until:
        clauses.append("m.timestamp<>''")
    if not include_internal:
        clauses.append("EXISTS(SELECT 1 FROM sessions s WHERE s.id=m.session_id AND s.is_internal=0)")
    if not include_subagents:
        clauses.append("EXISTS(SELECT 1 FROM sessions s WHERE s.id=m.session_id AND s.is_subagent=0)")
    if session_id:
        clauses.append('m.session_id IN (WITH RECURSIVE family(id) AS (SELECT ? UNION SELECT s.id FROM sessions s JOIN family p ON s.parent_session_id=p.id) SELECT id FROM family)' if include_subagents else 'm.session_id=?')
        args.append(session_id)
    if exclude_sessions:
        if not isinstance(exclude_sessions,list) or len(exclude_sessions)>200 or any(not isinstance(v,str) or not v or len(v)>2048 for v in exclude_sessions):
            raise ValueError('Некорректный список исключённых сессий (максимум 200)')
        roots=','.join('(?)' for _ in exclude_sessions)
        clauses.append('m.session_id NOT IN (WITH RECURSIVE family(id) AS (VALUES '+roots+' UNION SELECT s.id FROM sessions s JOIN family p ON s.parent_session_id=p.id) SELECT id FROM family)')
        args.extend(exclude_sessions)
    if engines is not None:
        if len(engines)>100 or any(not isinstance(v,str) or len(v)>100 for v in engines):
            raise ValueError('Некорректный список агентов')
        clauses.append('EXISTS(SELECT 1 FROM sessions s WHERE s.id=m.session_id AND s.provider IN ('+','.join('?' for _ in engines)+'))' if engines else '0')
        args.extend(engines)
    if machines is not None:
        if len(machines)>100 or any(not isinstance(v,str) or len(v)>100 for v in machines):
            raise ValueError('Некорректный список мест поиска')
        clauses.append('EXISTS(SELECT 1 FROM files mf WHERE mf.id=m.file_id AND mf.machine IN ('+','.join('?' for _ in machines)+'))' if machines else '0')
        args.extend(machines)
    if authors is not None:
        choices={'user':"m.role='user'",'agent':"m.role IN ('assistant','tool')"}
        if any(a not in choices for a in authors):raise ValueError('Неизвестный автор')
        clauses.append('('+' OR '.join(choices[a] for a in authors)+')' if authors else '0')
    for column, value, operator in (("project", project, "="), ("timestamp", since, ">="),
                                     ("timestamp", until, "<"), ("role", role, "=")):
        if value:
            clauses.append(f"m.{column} {operator} ?")
            args.append(value)
    for values, operator in ((projects,"IN"),(exclude_projects,"NOT IN")):
        if values:
            if len(values)>200 or any(not isinstance(v,str) or len(v)>1024 for v in values):
                raise ValueError("Некорректный список проектов")
            clauses.append("m.project " + operator + " (" + ",".join("?" for _ in values) + ")")
            args.extend(values)
    if categories is not None:
        category_sql={"user":"m.role='user'", "assistant":"(m.role='assistant' AND m.kind<>'reasoning'"+(" AND m.channel<>'final'" if context_mode else "")+")",
                      "reasoning":"m.kind='reasoning'", "tool":"m.role='tool'",
                      "final":"(m.role='assistant' AND m.channel='final')", "turn_end":"m.kind='turn_end'"}
        if any(c not in category_sql for c in categories):
            raise ValueError("Неизвестный тип сообщения")
        clauses.append("("+" OR ".join(category_sql[c] for c in categories)+")" if categories else "0")
    return (" AND " + " AND ".join(clauses)) if clauses else "", args


def search(database, query, mode="words", project="", since="", until="", role="", limit=30, offset=0,
           projects=None, exclude_projects=None, categories=None, sort="relevance",include_internal=False,
           group_threads=False, collapsed_threads=None, engines=None, control=None, count_total=True,machines=None,authors=None,include_subagents=False,session_id='',last_page=False,exclude_sessions=None):
    if control: control.check()
    since=normalize_time(since) or since
    until=normalize_time(until) or until
    query = query.strip()
    if session_id:
        from .session_view import resolve_session
        lookup=connect(database,readonly=True)
        try:session_id=resolve_session(lookup,session_id)
        finally:lookup.close()
    recent_requests = not query and not session_id
    if len(query) > 1000:
        raise ValueError("Запрос слишком длинный (максимум 1000 символов)")
    if role not in ("", "user", "assistant", "tool") or mode not in ("words", "substring",'semantic','hybrid'):
        raise ValueError("Неизвестный режим или роль")
    if sort not in ('relevance','date_desc','date_asc'):
        raise ValueError('Неизвестная сортировка')
    limit = max(1, min(int(limit), 100))
    offset = max(0, min(int(offset), 1000000))
    where, params = filters(project, since, until, role, projects, exclude_projects, categories,include_internal=include_internal,engines=engines,machines=machines,authors=authors,include_subagents=include_subagents,session_id=session_id,exclude_sessions=exclude_sessions)
    if last_page:count_total=True
    if collapsed_threads:
        if not isinstance(collapsed_threads, dict) or len(collapsed_threads)>200:
            raise ValueError('Некорректный список свернутых тредов')
        for session, message in collapsed_threads.items():
            if not isinstance(session,str) or len(session)>1024:
                raise ValueError('Некорректный тред')
            where += ' AND (m.session_id<>? OR m.id=?)'
            params.extend([session,int(message)])
    count_key = 'm.session_id' if group_threads else 'm.id'
    canonical="COALESCE((SELECT canonical_id FROM claude_message_duplicates d WHERE d.message_id=m.id),m.id)"
    if mode in ('semantic','hybrid') and query:
        started=time.monotonic()
        from .vectors import semantic_search
        ranked=semantic_search(database,query,where,params,control=control,since=since,until=until)
        if mode=='hybrid':
            lexical=search(database,query,'words',project,since,until,role,100,0,projects,exclude_projects,categories,sort,include_internal,collapsed_threads=collapsed_threads,engines=engines,control=control,count_total=False,machines=machines,authors=authors,include_subagents=include_subagents,session_id=session_id,exclude_sessions=exclude_sessions)['results']
            scores={};rows={}
            for source in (ranked,lexical):
                for rank,row in enumerate(source,1):
                    rows.setdefault(row['id'],row)
                    scores[row['id']]=scores.get(row['id'],0)+1/(60+rank)
            ranked=[dict(rows[id],fusion_score=scores[id]) for id in sorted(scores,key=scores.get,reverse=True)]
        if sort!='relevance':
            ranked.sort(key=lambda r:(r['timestamp'],r['id']),reverse=sort=='date_desc')
        if group_threads:
            seen=set();grouped=[]
            for row in ranked:
                if row['session_id'] not in seen:
                    seen.add(row['session_id']);grouped.append(row)
            ranked=grouped
        total=len(ranked)
        if last_page:offset=max(0,(total-1)//limit)*limit
        return dict(results=ranked[offset:offset+limit],total=total,page_count=(total+limit-1)//limit,has_more=offset+limit<total,
                    offset=offset,candidate_total=True,elapsed_ms=round((time.monotonic()-started)*1000,1))
    con = connect(database, readonly=True)
    started = time.monotonic()
    con.set_progress_handler(lambda: int(time.monotonic() - started > 10 or (control is not None and control.interrupted())), 10000)
    try:
        if recent_requests:
            # One latest matching user request per session. The correlated lookup
            # uses the session/role index and never loads the full message texts.
            latest = ("SELECT (SELECT m.id FROM messages m INDEXED BY messages_statistics WHERE m.session_id=recent_session.id "
                      "AND m.role='user' " + where +
                      " ORDER BY m.timestamp DESC,m.id DESC LIMIT 1) FROM sessions recent_session")
            body = 'FROM messages m WHERE m.id IN (' + latest + ')'
            # Session browsing is small enough to count exactly, so the UI can
            # show the real last page instead of a growing lower bound.
            total = con.execute('SELECT count(*) '+body,params).fetchone()[0]
            if last_page:offset=max(0,(total-1)//limit)*limit
            direction = 'ASC' if sort=='date_asc' else 'DESC'
            ids = [row['id'] for row in con.execute(
                'SELECT m.id '+body+' ORDER BY m.timestamp '+direction+',m.id '+direction+' LIMIT ? OFFSET ?',
                params+[limit+1,offset])]
            results = []
            for mid in ids[:limit]:
                result = read_message(database,mid,limit=500)
                results.append(dict(result,snippet=result['text']))
            known = offset+len(ids)
            return dict(results=results,total=total if total is not None else known,total_exact=total is not None,
                        page_count=(total+limit-1)//limit if total is not None else (known+limit-1)//limit,
                        has_more=len(ids)>limit,offset=offset,recent_requests=True,
                        elapsed_ms=round((time.monotonic()-started)*1000,1))
        if not query:
            total=con.execute('SELECT count(DISTINCT '+count_key+') FROM messages m WHERE 1=1 '+where,params).fetchone()[0]
            if last_page:offset=max(0,(total-1)//limit)*limit
            order='m.timestamp '+('ASC' if sort=='date_asc' else 'DESC')+',m.id'
            rows=con.execute('SELECT m.id,m.session_id FROM messages m WHERE 1=1 '+where+' ORDER BY '+order,params).fetchall()
            ids=[r['id'] for r in rows]
            if group_threads:
                seen_sessions=set();unique=[]
                for row in rows:
                    if row['session_id'] not in seen_sessions:unique.append(row['id']);seen_sessions.add(row['session_id'])
                ids=unique
            results=[]
            for mid in ids[offset:offset+limit]:
                result=read_message(database,mid,limit=500)
                results.append(dict(result,snippet=result['text']))
            return dict(results=results,total=total,total_exact=True,page_count=(total+limit-1)//limit,has_more=offset+limit<total,offset=offset,elapsed_ms=round((time.monotonic()-started)*1000,1))
        if mode == "words":
            words = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
            if not words:
                return {"results": [], "has_more": False}
            match = " AND ".join('"' + word + '"*' for word in words)
            table = "chunks_fts"
        elif len(query) >= 3:
            match = '"' + query.replace('"', '""') + '"'
            table = "chunks_substring"
        else:
            table = None
            match = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        if table:
            body=f"FROM {table} JOIN chunks c ON c.id={table}.rowid JOIN messages m ON m.id=c.message_id WHERE {table} MATCH ? {where}"
            representatives=f"SELECT COALESCE(MAX(CASE WHEN m.id={canonical} THEN m.id END),min(m.id)) {body} GROUP BY {canonical}"
            total=con.execute(f"SELECT count(DISTINCT {count_key}) FROM messages m WHERE m.id IN ({representatives})",[match]+params).fetchone()[0] if count_total else None
            order=f"{table}.rank,m.id,c.ordinal" if sort=='relevance' else "m.timestamp "+('DESC' if sort=='date_desc' else 'ASC')+",m.id,c.ordinal"
            sql = f"""SELECT m.id,m.session_id,m.project,m.timestamp,m.role,m.kind,m.channel,m.call_id,m.turn_id,
                       m.line_no,m.byte_offset,m.source_ref,COALESCE(NULLIF(f.origin_path,''),f.path) AS path,f.machine,(SELECT provider FROM sessions WHERE id=m.session_id) AS agent,substr(m.text,1,160) AS preview,length(m.text) AS text_length,
                       {canonical} AS duplicate_key,snippet({table},0,?,?,' … ',40) AS snippet
                       FROM {table} JOIN chunks c ON c.id={table}.rowid
                       JOIN messages m ON m.id=c.message_id JOIN files f ON f.id=m.file_id
                       WHERE {table} MATCH ? {where} ORDER BY {order}"""
            args = [MARK_START, MARK_END, match] + params
        else:
            body=f"FROM chunks c JOIN messages m ON m.id=c.message_id WHERE c.text LIKE ? ESCAPE '\\' {where}"
            representatives=f"SELECT COALESCE(MAX(CASE WHEN m.id={canonical} THEN m.id END),min(m.id)) {body} GROUP BY {canonical}"
            total=con.execute(f"SELECT count(DISTINCT {count_key}) FROM messages m WHERE m.id IN ({representatives})",[match]+params).fetchone()[0]
            order="m.timestamp "+('ASC' if sort=='date_asc' else 'DESC')+",m.id,c.ordinal"
            sql = f"""SELECT m.id,m.session_id,m.project,m.timestamp,m.role,m.kind,m.channel,m.call_id,m.turn_id,
                       m.line_no,m.byte_offset,m.source_ref,COALESCE(NULLIF(f.origin_path,''),f.path) AS path,f.machine,(SELECT provider FROM sessions WHERE id=m.session_id) AS agent,substr(c.text,1,300) AS snippet,length(m.text) AS text_length
                       FROM chunks c JOIN messages m ON m.id=c.message_id JOIN files f ON f.id=m.file_id
                       WHERE c.text LIKE ? ESCAPE '\\' AND m.id IN ({representatives}) ORDER BY {order}"""
            args = [match,match] + params
        if last_page:offset=max(0,(total-1)//limit)*limit
        results, seen = [], set()
        for row in con.execute(sql, args):
            key=row['session_id'] if group_threads else (row['duplicate_key'] if table else row['id'])
            if key in seen:
                continue
            seen.add(key)
            if len(seen) <= offset:
                continue
            result = dict(row)
            result.pop('duplicate_key',None)
            if not table:
                start = result["snippet"].casefold().find(query.casefold())
                if start >= 0:
                    snip = result["snippet"]
                    result["snippet"] = snip[:start] + MARK_START + snip[start:start+len(query)] + MARK_END + snip[start+len(query):]
            results.append(result)
            if len(results) > limit:
                break
        known=offset+len(results)
        return {"results": results[:limit], "has_more": len(results) > limit,
                "offset":offset,
                "total":total if total is not None else known,"total_exact":total is not None or len(results)<=limit,
                "page_count":((total if total is not None else known)+limit-1)//limit,
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}
    except Exception:
        if control: control.check()
        raise
    finally:
        con.close()


def status(database):
    con = connect(database, readonly=True)
    try:
        counts = {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in ("messages", "chunks", "files", "import_errors")}
        counts['stored_messages']=counts['messages']
        counts['duplicate_messages']=con.execute('SELECT count(*) FROM claude_message_duplicates').fetchone()[0]
        counts['messages']-=counts['duplicate_messages']
        counts["sessions"] = con.execute("SELECT count(DISTINCT session_id) FROM messages m WHERE NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id)").fetchone()[0]
        projects = [r[0] for r in con.execute("SELECT DISTINCT project FROM messages ORDER BY project")]
        row = con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        last_run = dict(row) if row else None
        if last_run:
            last_run["stats"] = json.loads(last_run.pop("stats_json"))
        from .vectors import vector_status
        engines=[dict(agent=r[0],messages=r[1]) for r in con.execute('SELECT s.provider,count(*) FROM messages m JOIN sessions s ON s.id=m.session_id WHERE NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id) GROUP BY s.provider')]
        sources=[dict(r) for r in con.execute('SELECT id,agent,machine,transport,status,error,updated_at,last_success_at,enabled FROM ingest_sources ORDER BY agent,machine,id')]
        latest=max((r['last_success_at'] for r in sources if r['enabled']),default='')
        machines=[r[0] for r in con.execute('SELECT DISTINCT machine FROM files ORDER BY machine')]
        return dict(counts=counts, projects=projects, last_run=last_run,engines=engines,semantic=vector_status(con),sources=sources,sources_updated_at=latest,machines=machines)
    finally:
        con.close()


def read_message(database, message_id, start=0, limit=20000,*,full=False):
    start, limit = max(0, int(start)), max(1, min(int(limit), 50000))
    if full:start,limit=0,2147483647
    con = connect(database, readonly=True)
    try:
        row = con.execute("SELECT m.id,m.session_id,m.project,m.timestamp,m.role,m.kind,m.channel,m.call_id,m.turn_id,"
                          "m.line_no,m.byte_offset,m.source_ref,COALESCE(NULLIF(f.origin_path,''),f.path) AS path,f.machine,(SELECT provider FROM sessions WHERE id=m.session_id) AS agent,length(m.text) AS text_length,substr(m.text,?,?) AS text "
                          "FROM messages m JOIN files f ON f.id=m.file_id WHERE m.id=?",
                          (start+1, limit, int(message_id))).fetchone()
        if not row:
            raise LookupError("Сообщение не найдено")
        next_start = start + len(row["text"])
        return dict(row, start=start, next_start=next_start, has_more=next_start < row["text_length"])
    finally:
        con.close()


def context_filters(categories=None, authors=None, types=None):
    extra,args=filters(categories=categories,context_mode=True)
    if authors is not None:
        choices={'user':"m.role='user'",'agent':"(m.role IN ('assistant','tool') OR m.kind='turn_end')"}
        if any(a not in choices for a in authors):
            raise ValueError('Неизвестный автор')
        extra+=' AND ('+' OR '.join(choices[a] for a in authors)+')' if authors else ' AND 0'
    if types:
        choices={'text':"m.kind='text'",'final':"(m.role='assistant' AND m.channel='final')",
                 'reasoning':"m.kind='reasoning'",'tool':"m.role='tool'",'turn_end':"m.kind='turn_end'"}
        if any(t not in choices for t in types):
            raise ValueError('Неизвестный тип сообщения')
        extra+=' AND ('+' OR '.join(choices[t] for t in types)+')'
    return extra,args


def context(database, message_id, radius=5, categories=None, authors=None, types=None):
    radius = max(1, min(int(radius), 30))
    con = connect(database, readonly=True)
    try:
        row = con.execute("SELECT session_id,file_id,line_no,part FROM messages WHERE id=?", (int(message_id),)).fetchone()
        if not row:
            raise LookupError("Сообщение не найдено")
        # Source line order remains valid even after an old file is reimported.
        extra, extra_args=context_filters(categories,authors,types)
        anchor=[row['session_id'],row['file_id'],row['line_no'],row['part']]
        before = con.execute("SELECT m.id FROM messages m WHERE session_id=? AND file_id=? AND (line_no,part)<(?,?) "+extra+" ORDER BY line_no DESC,part DESC LIMIT ?",
                             anchor+extra_args+[radius]).fetchall()
        after = con.execute("SELECT m.id FROM messages m WHERE session_id=? AND file_id=? AND (line_no,part)>(?,?) "+extra+" ORDER BY line_no,part LIMIT ?",
                            anchor+extra_args+[radius]).fetchall()
        include=con.execute("SELECT m.id FROM messages m WHERE m.id=?"+extra,[int(message_id)]+extra_args).fetchone()
        ids = [r[0] for r in reversed(before)] + ([int(message_id)] if include else []) + [r[0] for r in after]
        return {"session_id": row["session_id"], "messages": [read_message(database, i, limit=4000) for i in ids],
                "selected_id": int(message_id)}
    finally:
        con.close()


def session_page(database, session_id, page=0, limit=30, categories=None, authors=None, types=None,**options):
    from .session_view import paged_session
    return paged_session(database,session_id,page,limit,categories,authors,types,**options)


def final_answer(database, message_id):
    con=connect(database,readonly=True)
    try:
        selected=con.execute("SELECT session_id,file_id,line_no,part,turn_id,kind,channel FROM messages WHERE id=?",(int(message_id),)).fetchone()
        if not selected:
            raise LookupError("Сообщение не найдено")
        where=" AND turn_id=?" if selected['turn_id'] else ""
        params=[selected['session_id'],selected['file_id'],selected['line_no'],selected['part']]+([selected['turn_id']] if selected['turn_id'] else [])
        row=con.execute("SELECT id FROM messages WHERE session_id=? AND file_id=? AND (line_no,part)>=(?,?) AND role='assistant' "
                        "AND kind='text' AND channel='final'"+where+" ORDER BY line_no,part LIMIT 1",params).fetchone()
        if not row:
            return {"found":False,"message_id":None}
        return {"found":True,"message_id":row[0],"same_turn":bool(selected['turn_id'])}
    finally:
        con.close()
