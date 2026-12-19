"""User bookmarks, persisted alongside the indexed logs."""
from .db import connect
from .session_view import resolve_session


def favorites(database):
    con=connect(database,readonly=True)
    try:
        return {'sessions':[dict(r) for r in con.execute('SELECT s.id AS session_id,s.provider AS agent,s.machine,s.project,s.launch_project,s.started_at,f.created_at,f.title FROM session_favorites f JOIN sessions s ON s.id=f.session_id ORDER BY f.created_at DESC,s.id')]}
    finally:con.close()


def set_favorite(database,session_id,favorite=None,title=None):
    if title is not None:
        if not isinstance(title,str) or len(title)>160 or any(ord(c)<32 for c in title):raise ValueError('Название должно быть строкой до 160 символов без переводов строк')
        title=title.strip()
    if type(favorite) is not bool and not (favorite is None and title is not None):raise ValueError('favorite должен быть true или false')
    if favorite is False and title is not None:raise ValueError('Переименование и удаление — отдельные операции')
    con=connect(database)
    try:
        sid=resolve_session(con,session_id)
        with con:
            if favorite is True:con.execute('INSERT OR IGNORE INTO session_favorites(session_id) VALUES(?)',(sid,))
            elif favorite is False:con.execute('DELETE FROM session_favorites WHERE session_id=?',(sid,))
            if title is not None:
                cursor=con.execute('UPDATE session_favorites SET title=? WHERE session_id=?',(title,sid))
                if not cursor.rowcount:raise LookupError('Сессия не добавлена в избранное')
        row=con.execute('SELECT title FROM session_favorites WHERE session_id=?',(sid,)).fetchone()
        return dict(session_id=sid,favorite=row is not None,title=row[0] if row else '')
    finally:con.close()
