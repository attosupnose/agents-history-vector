"""Shared native events in Claude forks: one search result, all branch contexts."""
import hashlib,json,time

VISIBLE="NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id)"

def reconcile(con,deadline=None,progress=None):
    started=time.monotonic();count=0
    con.execute('DELETE FROM claude_pending_messages WHERE message_id IN (SELECT q.message_id FROM claude_pending_messages q JOIN claude_message_identities i ON i.message_id=q.message_id)')
    rows=con.execute("SELECT m.id,m.source_key,m.role,m.kind,m.timestamp,m.text,s.id AS sid,s.source_id FROM claude_pending_messages q CROSS JOIN messages m JOIN sessions s ON s.id=m.session_id WHERE m.id=q.message_id AND s.provider='claude' ORDER BY q.message_id")
    for row in rows:
        key=row['source_key'] or '';suffix=None
        for marker in (':response:',':event:',':turn:'):
            if marker in key:suffix=key.split(marker,1)[1];break
        namespace=row['sid'][:-len(row['source_id'])] if row['source_id'] else row['sid']
        # Missing IDs use file-local line numbers, never a global identity.
        if not suffix or suffix.startswith('line:'):identity='unique:'+str(row['id'])
        else:identity=hashlib.sha256(json.dumps([namespace,marker,suffix,row['role'],row['kind'],row['timestamp'],hashlib.sha256(row['text'].encode()).hexdigest()]).encode()).hexdigest()
        con.execute('INSERT INTO claude_message_identities VALUES(?,?)',(row['id'],identity))
        con.execute('DELETE FROM claude_pending_messages WHERE message_id=?',(row['id'],))
        con.execute('INSERT OR IGNORE INTO claude_dirty_identities VALUES(?)',(identity,));count+=1
        if count%500==0:
            con.commit()
            if deadline and time.monotonic()>=deadline:break
    con.commit()
    groups=0
    for dirty in list(con.execute('SELECT identity FROM claude_dirty_identities')):
        group=con.execute("SELECT m.id FROM claude_message_identities i JOIN messages m ON m.id=i.message_id WHERE i.identity=? ORDER BY (m.channel='final') DESC,m.id",(dirty[0],)).fetchall()
        if group:
            canonical=group[0][0]
            con.executemany('DELETE FROM claude_message_duplicates WHERE message_id=?',[(r[0],) for r in group])
            con.executemany('INSERT INTO claude_message_duplicates VALUES(?,?)',[(r[0],canonical) for r in group[1:]])
        con.execute('DELETE FROM claude_dirty_identities WHERE identity=?',(dirty[0],));groups+=1
        if groups%500==0:
            con.commit()
            if deadline and time.monotonic()>=deadline:break
    con.commit()
    result=dict(identities_added=count,groups_updated=groups,aliases=con.execute('SELECT count(*) FROM claude_message_duplicates').fetchone()[0],elapsed_seconds=round(time.monotonic()-started,2))
    if progress:progress(dict(source='Общая история Claude',**result))
    return result
