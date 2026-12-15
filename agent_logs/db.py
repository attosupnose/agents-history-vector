import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_id TEXT NOT NULL,
 project TEXT NOT NULL DEFAULT '', started_at TEXT NOT NULL DEFAULT '', is_internal INTEGER NOT NULL DEFAULT 0,
 machine TEXT NOT NULL DEFAULT 'local',is_subagent INTEGER NOT NULL DEFAULT 0,parent_session_id TEXT NOT NULL DEFAULT '',
 launch_project TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS session_favorites (
 session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),title TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS files (
 id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, identity TEXT NOT NULL DEFAULT '',
 generation INTEGER NOT NULL DEFAULT 1, offset INTEGER NOT NULL DEFAULT 0,
 line_no INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0,
 mtime_ns INTEGER NOT NULL DEFAULT 0, head_len INTEGER NOT NULL DEFAULT 0,
 head_hash TEXT NOT NULL DEFAULT '', tail_hash TEXT NOT NULL DEFAULT '',
 session_id TEXT REFERENCES sessions(id), project TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL DEFAULT '', parser_version INTEGER NOT NULL DEFAULT 4, turn_id TEXT NOT NULL DEFAULT '',
 agent TEXT NOT NULL DEFAULT '', source_id TEXT NOT NULL DEFAULT '', machine TEXT NOT NULL DEFAULT 'local',
 origin_path TEXT NOT NULL DEFAULT '', context_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS claude_snapshots (
 namespace TEXT NOT NULL,digest TEXT NOT NULL,file_id INTEGER NOT NULL REFERENCES files(id),
 generation INTEGER NOT NULL,size INTEGER NOT NULL,line_no INTEGER NOT NULL,context_json TEXT NOT NULL,
 PRIMARY KEY(namespace,digest)
);
CREATE TABLE IF NOT EXISTS claude_snapshot_aliases (
 file_id INTEGER PRIMARY KEY REFERENCES files(id),namespace TEXT NOT NULL,digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
 id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 file_id INTEGER NOT NULL REFERENCES files(id), generation INTEGER NOT NULL,
 line_no INTEGER NOT NULL, byte_offset INTEGER NOT NULL, part INTEGER NOT NULL DEFAULT 0,
 timestamp TEXT NOT NULL DEFAULT '', role TEXT NOT NULL, kind TEXT NOT NULL,
 channel TEXT NOT NULL DEFAULT '', call_id TEXT NOT NULL DEFAULT '',
 project TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, turn_id TEXT NOT NULL DEFAULT '',
 source_key TEXT, source_ref TEXT NOT NULL DEFAULT '',
 UNIQUE(file_id, generation, line_no, part)
);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS messages_filters ON messages(project, timestamp, role);
CREATE INDEX IF NOT EXISTS messages_file ON messages(file_id);
CREATE INDEX IF NOT EXISTS messages_role ON messages(role);
CREATE INDEX IF NOT EXISTS messages_time ON messages(timestamp DESC,id DESC);
CREATE INDEX IF NOT EXISTS messages_statistics ON messages(session_id,role,kind,channel,project,file_id,timestamp);
CREATE UNIQUE INDEX IF NOT EXISTS messages_source_key ON messages(source_key);
CREATE TABLE IF NOT EXISTS source_entities (
 source_key TEXT PRIMARY KEY, revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_sources (
 id TEXT PRIMARY KEY,agent TEXT NOT NULL,machine TEXT NOT NULL,transport TEXT NOT NULL,
 location TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'pending',error TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL DEFAULT '',enabled INTEGER NOT NULL DEFAULT 1,last_success_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS usage_calls (
 id TEXT PRIMARY KEY,agent TEXT NOT NULL,machine TEXT NOT NULL DEFAULT 'local',session_id TEXT REFERENCES sessions(id),
 file_id INTEGER REFERENCES files(id),turn_id TEXT NOT NULL DEFAULT '',timestamp TEXT NOT NULL DEFAULT '',
 model TEXT NOT NULL DEFAULT 'unknown',provider TEXT NOT NULL DEFAULT '',granularity TEXT NOT NULL DEFAULT 'request',
 input_total INTEGER,input_uncached INTEGER,cache_read INTEGER,cache_write INTEGER,cache_write_5m INTEGER,cache_write_1h INTEGER,
 output INTEGER,reasoning INTEGER,duration_ms REAL,ttft_ms REAL,web_search_requests INTEGER,web_fetch_requests INTEGER,
 reported_cost_usd REAL,status TEXT NOT NULL DEFAULT '',request_kind TEXT NOT NULL DEFAULT '',effort TEXT NOT NULL DEFAULT '',
 speed TEXT NOT NULL DEFAULT '',details_json TEXT NOT NULL DEFAULT '{}',revision_time TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS usage_agent ON usage_calls(agent,machine,model);
CREATE INDEX IF NOT EXISTS usage_file ON usage_calls(file_id);
CREATE INDEX IF NOT EXISTS usage_turn ON usage_calls(session_id,turn_id,request_kind);
CREATE TABLE IF NOT EXISTS claude_message_identities (
 message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,identity TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS claude_identity ON claude_message_identities(identity,message_id);
CREATE TABLE IF NOT EXISTS claude_dirty_identities (identity TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS claude_message_duplicates (
 message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
 canonical_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS claude_duplicate_canonical ON claude_message_duplicates(canonical_id);
CREATE TABLE IF NOT EXISTS maintenance_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS claude_pending_messages(message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS semantic_pending(message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE);
CREATE TRIGGER IF NOT EXISTS classify_context_ai AFTER INSERT ON messages
 WHEN new.role='user' AND (ltrim(new.text) LIKE '<environment_context>%' OR ltrim(new.text) LIKE '# AGENTS.md instructions%') BEGIN
 UPDATE messages SET role='system',kind='session_context' WHERE id=new.id;
END;
CREATE TRIGGER IF NOT EXISTS classify_context_au AFTER UPDATE OF text,role ON messages
 WHEN new.role='user' AND (ltrim(new.text) LIKE '<environment_context>%' OR ltrim(new.text) LIKE '# AGENTS.md instructions%') BEGIN
 UPDATE messages SET role='system',kind='session_context' WHERE id=new.id;
END;
CREATE TRIGGER IF NOT EXISTS maintenance_messages_ai AFTER INSERT ON messages BEGIN
 INSERT OR IGNORE INTO claude_pending_messages SELECT new.id WHERE EXISTS(SELECT 1 FROM sessions WHERE id=new.session_id AND provider='claude');
 INSERT OR IGNORE INTO semantic_pending SELECT new.id WHERE new.role IN ('user','assistant','tool') AND new.kind<>'session_context' AND EXISTS(SELECT 1 FROM sessions WHERE id=new.session_id AND is_internal=0);
END;
CREATE TRIGGER IF NOT EXISTS maintenance_messages_au AFTER UPDATE OF text,timestamp,role,kind,source_key,session_id,channel ON messages
 WHEN old.text IS NOT new.text OR old.timestamp IS NOT new.timestamp OR old.role IS NOT new.role OR old.kind IS NOT new.kind OR old.source_key IS NOT new.source_key OR old.session_id IS NOT new.session_id OR old.channel IS NOT new.channel BEGIN
 INSERT OR IGNORE INTO claude_pending_messages SELECT new.id WHERE EXISTS(SELECT 1 FROM sessions WHERE id=new.session_id AND provider='claude');
 INSERT OR IGNORE INTO semantic_pending SELECT new.id WHERE new.role IN ('user','assistant','tool') AND new.kind<>'session_context' AND EXISTS(SELECT 1 FROM sessions WHERE id=new.session_id AND is_internal=0);
END;
CREATE TRIGGER IF NOT EXISTS maintenance_session_au AFTER UPDATE OF is_internal ON sessions WHEN old.is_internal<>new.is_internal AND new.is_internal=0 BEGIN
 INSERT OR IGNORE INTO semantic_pending SELECT id FROM messages WHERE session_id=new.id AND role IN ('user','assistant','tool') AND kind<>'session_context';
END;
CREATE TRIGGER IF NOT EXISTS maintenance_duplicates_ai AFTER INSERT ON claude_message_duplicates BEGIN
 DELETE FROM semantic_pending WHERE message_id=new.message_id;
END;
CREATE TRIGGER IF NOT EXISTS maintenance_duplicates_ad AFTER DELETE ON claude_message_duplicates BEGIN
 INSERT OR IGNORE INTO semantic_pending SELECT id FROM messages WHERE id=old.message_id AND role IN ('user','assistant','tool') AND kind<>'session_context';
END;
CREATE TRIGGER IF NOT EXISTS claude_identity_bu BEFORE UPDATE OF text,timestamp,role,kind,source_key,session_id,channel ON messages
 WHEN old.text IS NOT new.text OR old.timestamp IS NOT new.timestamp OR old.role IS NOT new.role OR old.kind IS NOT new.kind OR old.source_key IS NOT new.source_key OR old.session_id IS NOT new.session_id OR old.channel IS NOT new.channel BEGIN
 INSERT OR IGNORE INTO claude_dirty_identities SELECT identity FROM claude_message_identities WHERE message_id=old.id;
 DELETE FROM claude_message_identities WHERE message_id=old.id;
 DELETE FROM claude_message_duplicates WHERE message_id=old.id OR canonical_id=old.id;
END;
CREATE TRIGGER IF NOT EXISTS claude_identity_bd BEFORE DELETE ON messages BEGIN
 INSERT OR IGNORE INTO claude_dirty_identities SELECT identity FROM claude_message_identities WHERE message_id=old.id;
END;
CREATE TABLE IF NOT EXISTS usage_checkpoints (
 file_id INTEGER PRIMARY KEY REFERENCES files(id),generation INTEGER NOT NULL,offset INTEGER NOT NULL DEFAULT 0,
 line_no INTEGER NOT NULL DEFAULT 0,state_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS usage_session_states (
 session_id TEXT PRIMARY KEY REFERENCES sessions(id),agent TEXT NOT NULL,machine TEXT NOT NULL,
 observed_at TEXT NOT NULL,reported_cost_usd REAL,api_duration_ms REAL,api_no_retries_ms REAL,
 tool_duration_ms REAL,total_duration_ms REAL,lines_added INTEGER,lines_removed INTEGER,unknown_model_cost INTEGER
);
CREATE TABLE IF NOT EXISTS usage_limits (
 source_id TEXT NOT NULL,agent TEXT NOT NULL,machine TEXT NOT NULL,window TEXT NOT NULL,
 observed_at TEXT NOT NULL,used_percent REAL,window_minutes INTEGER,resets_at TEXT,
 PRIMARY KEY(source_id,window)
);
CREATE TABLE IF NOT EXISTS chunks (
 id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
 ordinal INTEGER NOT NULL, text TEXT NOT NULL, UNIQUE(message_id, ordinal)
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
 text, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_substring USING fts5(
 text, content='chunks', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
 INSERT INTO chunks_fts(rowid,text) VALUES(new.id,new.text);
 INSERT INTO chunks_substring(rowid,text) VALUES(new.id,new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
 INSERT INTO chunks_fts(chunks_fts,rowid,text) VALUES('delete',old.id,old.text);
 INSERT INTO chunks_substring(chunks_substring,rowid,text) VALUES('delete',old.id,old.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
 INSERT INTO chunks_fts(chunks_fts,rowid,text) VALUES('delete',old.id,old.text);
 INSERT INTO chunks_fts(rowid,text) VALUES(new.id,new.text);
 INSERT INTO chunks_substring(chunks_substring,rowid,text) VALUES('delete',old.id,old.text);
 INSERT INTO chunks_substring(rowid,text) VALUES(new.id,new.text);
END;
CREATE TABLE IF NOT EXISTS runs (
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
 status TEXT NOT NULL, stats_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS import_errors (
 id INTEGER PRIMARY KEY, file_id INTEGER REFERENCES files(id), generation INTEGER NOT NULL,
 line_no INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(file_id,generation,line_no)
);
PRAGMA user_version=9;
"""


def connect(path, readonly=False):
    path = Path(path)
    if readonly:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        import sqlite_vec
        con.enable_load_extension(True)
        sqlite_vec.load(con)
        con.enable_load_extension(False)
    except ImportError:
        pass
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=10000")
    if readonly:
        con.execute("PRAGMA query_only=ON")
    return con


def initialize(path):
    con = connect(path)
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9):
            raise RuntimeError(f"Unsupported schema version: {version}")
        con.execute("PRAGMA journal_mode=WAL")
        if version == 1:
            with con:
                con.execute("ALTER TABLE messages ADD COLUMN turn_id TEXT NOT NULL DEFAULT ''")
                con.execute("ALTER TABLE files ADD COLUMN parser_version INTEGER NOT NULL DEFAULT 1")
        if version in (1,2):
            with con:
                con.execute("ALTER TABLE files ADD COLUMN turn_id TEXT NOT NULL DEFAULT ''")
        if version in (1,2,3):
            columns={r[1] for r in con.execute('PRAGMA table_info(sessions)')}
            if 'is_internal' not in columns:
                with con:
                    con.execute("ALTER TABLE sessions ADD COLUMN is_internal INTEGER NOT NULL DEFAULT 0")
        if version:
            columns={r[1] for r in con.execute('PRAGMA table_info(messages)')}
            with con:
                if 'source_key' not in columns:
                    con.execute('ALTER TABLE messages ADD COLUMN source_key TEXT')
                if 'source_ref' not in columns:
                    con.execute("ALTER TABLE messages ADD COLUMN source_ref TEXT NOT NULL DEFAULT ''")
            for table,fields in {'sessions':{'machine':"TEXT NOT NULL DEFAULT 'local'",'is_subagent':'INTEGER NOT NULL DEFAULT 0','parent_session_id':"TEXT NOT NULL DEFAULT ''",'launch_project':"TEXT NOT NULL DEFAULT ''"},
                                 'session_favorites':{'title':"TEXT NOT NULL DEFAULT ''"},
                                 'ingest_sources':{'last_success_at':"TEXT NOT NULL DEFAULT ''"},
                                 'files':{'agent':"TEXT NOT NULL DEFAULT ''",'source_id':"TEXT NOT NULL DEFAULT ''",
                                          'machine':"TEXT NOT NULL DEFAULT 'local'",'origin_path':"TEXT NOT NULL DEFAULT ''",
                                          'context_json':"TEXT NOT NULL DEFAULT '{}'"}}.items():
                columns={r[1] for r in con.execute('PRAGMA table_info('+table+')')}
                if not columns:continue  # Older schemas create new tables below.
                with con:
                    for field,definition in fields.items():
                        if field not in columns:con.execute(f'ALTER TABLE {table} ADD COLUMN {field} {definition}')
        con.executescript(SCHEMA)
        if not con.execute("SELECT 1 FROM maintenance_state WHERE key='launch_projects_v1'").fetchone():
            with con:
                con.execute("UPDATE sessions SET launch_project=CASE WHEN provider='codex' AND project<>'' THEN project ELSE COALESCE((SELECT m.project FROM messages m WHERE m.session_id=sessions.id AND m.project<>'' ORDER BY m.file_id,m.line_no,m.part LIMIT 1),project) END WHERE launch_project=''")
                con.execute("INSERT INTO maintenance_state VALUES('launch_projects_v1','ready')")
        if not con.execute("SELECT 1 FROM maintenance_state WHERE key='claude_subagents_v1'").fetchone():
            with con:
                con.execute("UPDATE sessions SET is_subagent=1,parent_session_id=substr(id,1,instr(id,':agent:')-1) WHERE provider='claude' AND instr(id,':agent:')>0")
                con.execute("INSERT INTO maintenance_state VALUES('claude_subagents_v1','ready')")
        if not con.execute("SELECT 1 FROM maintenance_state WHERE key='pending_queues_v1'").fetchone():
            # One migration scan; subsequent imports use transactional triggers.
            semantic=con.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_messages'").fetchone()
            with con:
                con.execute("INSERT OR IGNORE INTO claude_pending_messages SELECT m.id FROM messages m JOIN sessions s ON s.id=m.session_id LEFT JOIN claude_message_identities i ON i.message_id=m.id WHERE s.provider='claude' AND i.message_id IS NULL")
                join=' LEFT JOIN semantic_messages v ON v.message_id=m.id' if semantic else ''
                missing=' AND v.message_id IS NULL' if semantic else ''
                con.execute("INSERT OR IGNORE INTO semantic_pending SELECT m.id FROM messages m JOIN sessions s ON s.id=m.session_id"+join+" WHERE m.role IN ('user','assistant','tool') AND m.kind<>'session_context' AND s.is_internal=0 AND NOT EXISTS(SELECT 1 FROM claude_message_duplicates d WHERE d.message_id=m.id)"+missing)
                con.execute("INSERT INTO maintenance_state VALUES('pending_queues_v1','ready')")
    finally:
        con.close()


def backup(path, target):
    target = Path(target).resolve()
    if target.exists() or target == Path(path).resolve():
        raise ValueError("Backup target must be a new file")
    target.parent.mkdir(parents=True, exist_ok=True)
    src, dst = connect(path, readonly=True), sqlite3.connect(target)
    try:
        src.execute('BEGIN')
        src.backup(dst)
    finally:
        dst.close()
        src.close()
