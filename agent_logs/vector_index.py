"""Date-partitioned exact index; copies existing vectors without model inference."""
import time

SCHEMA='''
CREATE VIRTUAL TABLE IF NOT EXISTS message_vectors_date USING vec0(
 day text partition key,stamp text,embedding float[384] distance_metric=cosine
);
CREATE TRIGGER IF NOT EXISTS semantic_partition_delete AFTER DELETE ON semantic_units BEGIN
 DELETE FROM message_vectors_date WHERE rowid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS semantic_partition_timestamp AFTER UPDATE OF timestamp ON messages WHEN old.timestamp IS NOT new.timestamp BEGIN
 DELETE FROM message_vectors_date WHERE rowid IN (SELECT id FROM semantic_units WHERE message_id=new.id);
 INSERT INTO message_vectors_date(rowid,day,stamp,embedding)
 SELECT u.id,substr(new.timestamp,1,10),new.timestamp,v.embedding
 FROM semantic_units u CROSS JOIN message_vectors v WHERE u.message_id=new.id AND v.rowid=u.id;
END;
'''


def ensure(con):
    # The default 2 MiB page cache thrashes when writing many daily partitions.
    con.execute('PRAGMA cache_size=-65536')
    con.executescript(SCHEMA)


def backfill(con,deadline=None,progress=None):
    if con.execute("SELECT 1 FROM semantic_profile WHERE key='date_index_ready'").fetchone():
        return True
    row=con.execute("SELECT value FROM semantic_profile WHERE key='date_index_cursor'").fetchone()
    cursor=int(row[0]) if row else 0
    last_report=time.monotonic()
    while deadline is None or time.monotonic()<deadline:
        ids=[r[0] for r in con.execute('SELECT id FROM semantic_units WHERE id>? ORDER BY id LIMIT 10000',(cursor,))]
        if not ids:
            with con:con.execute("INSERT OR REPLACE INTO semantic_profile VALUES('date_index_ready','1')")
            return True
        end=ids[-1]
        with con:
            con.execute('''INSERT INTO message_vectors_date(rowid,day,stamp,embedding)
                SELECT u.id,substr(m.timestamp,1,10),m.timestamp,v.embedding
                FROM semantic_units u CROSS JOIN messages m CROSS JOIN message_vectors v
                WHERE u.id>? AND u.id<=? AND m.id=u.message_id AND v.rowid=u.id
                AND NOT EXISTS(SELECT 1 FROM message_vectors_date copied WHERE copied.rowid=u.id)''',(cursor,end))
            con.execute("INSERT OR REPLACE INTO semantic_profile VALUES('date_index_cursor',?)",(str(end),))
        cursor=end
        if progress and time.monotonic()-last_report>=10:
            progress(dict(source='Индекс по датам',copied_through=cursor))
            last_report=time.monotonic()
    return False
