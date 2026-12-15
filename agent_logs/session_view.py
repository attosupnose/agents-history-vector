"""Session lookup and viewport-sized pages without nested scrolling."""
import math
import re

from .db import connect


def resolve_session(con, value):
    value=str(value).strip()
    if not value or len(value)>2048:
        raise ValueError('Укажи ID сессии или имя JSONL-файла')
    exact=con.execute('SELECT id FROM sessions WHERE id=?',(value,)).fetchone()
    if exact:return exact[0]
    name=re.split(r'[/\\]',value)[-1]
    if name.lower().endswith('.jsonl'):name=name[:-6]
    rows=con.execute('SELECT s.id FROM sessions s WHERE s.source_id=? AND EXISTS(SELECT 1 FROM messages m WHERE m.session_id=s.id) ORDER BY s.id',(name,)).fetchall()
    if not rows:raise LookupError('Сессия не найдена: '+name)
    if len(rows)>1:
        raise ValueError('Несколько сессий с таким ID. Укажи полный ID: '+', '.join(r[0] for r in rows[:5]))
    return rows[0][0]


def preview_size(text, columns, line_limit):
    """Keep a readable preview bounded by wrapped lines, including blank lines."""
    used=0;end=0
    for line in text.splitlines(keepends=True):
        lines=max(1,math.ceil(len(line.rstrip('\r\n'))/columns))
        if used+lines>line_limit:
            end+=max(0,line_limit-used)*columns
            return max(1,min(end,len(text))),line_limit
        used+=lines;end+=len(line)
    return max(1,len(text)),max(1,used)


def paged_session(database, session_id, page=0, limit=30, categories=None,authors=None,types=None,
                  anchor=None,include_subagents=False,viewport_height=None,viewport_width=None):
    from .search import context_filters,read_message
    page=max(-1,min(int(page),100000));limit=max(1,min(int(limit),100))
    con=connect(database,readonly=True)
    try:
        sid=resolve_session(con,session_id)
        info=dict(con.execute("SELECT s.id AS session_id,s.launch_project,s.project,s.provider AS agent,s.machine,COALESCE(f.title,'') AS title FROM sessions s LEFT JOIN session_favorites f ON f.session_id=s.id WHERE s.id=?",(sid,)).fetchone())
        anchor=int(anchor) if anchor else None
        scope='m.session_id=?'
        if include_subagents:
            scope='m.session_id IN (WITH RECURSIVE family(id) AS (SELECT ? UNION SELECT s.id FROM sessions s JOIN family p ON s.parent_session_id=p.id) SELECT id FROM family)'
        extra,args=context_filters(categories,authors,types)
        # A navigation target remains visible even when excluded by the view filters.
        # The checkboxes are preserved; only this explicitly requested target is added.
        match='(1=1 '+extra+')'
        if anchor:match='('+match+' OR m.id=?)';args.append(anchor)
        order='m.timestamp,m.file_id,m.line_no,m.part' if include_subagents else 'f.path,m.line_no,m.part'
        rows=con.execute('SELECT m.id,substr(m.text,1,1200) AS preview FROM messages m JOIN files f ON f.id=m.file_id WHERE '+scope+' AND '+match+' ORDER BY '+order,[sid]+args).fetchall()
        adaptive=viewport_height is not None
        budget=max(240,min(int(viewport_height or 900),2400)-310)
        width=max(220,min(int(viewport_width or 700),2400))
        columns=max(22,int((width-48)/7.2))
        line_limit=max(3,min(16,int((budget-150)/22)))
        pages=[];current=[];height=0;previews={}
        for row in rows:
            chars,lines=preview_size(row['preview'],columns,line_limit) if adaptive else (4000,0)
            estimate=190+lines*22
            if current and ((adaptive and height+estimate>budget) or len(current)>=limit):
                pages.append(current);current=[];height=0
            current.append(row['id']);height+=estimate;previews[row['id']]=chars
        if current:pages.append(current)
        if page==-1:page=max(0,len(pages)-1)
        page=min(page,max(0,len(pages)-1))
        if anchor:
            page=next((n for n,ids in enumerate(pages) if anchor in ids),page)
        ids=pages[page] if pages else []
        final=con.execute("SELECT id FROM messages WHERE session_id=? AND role='assistant' AND kind='text' AND channel='final' ORDER BY file_id DESC,line_no DESC,part DESC LIMIT 1",(sid,)).fetchone()
        return dict(messages=[read_message(database,mid,limit=previews[mid],full=adaptive and len(ids)==1) for mid in ids],session_id=sid,page=page,
                    total=len(rows),page_count=len(pages),has_more=page+1<len(pages),selected_id=anchor,
                    final_message_id=final[0] if final else None,session=info)
    finally:
        con.close()
