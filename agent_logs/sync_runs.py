"""Persistent refresh history and per-run logs, separate from the search database."""
import json
import re
import sqlite3
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path

from .ingest import index_lock
from .text_report import RefreshReporter


def stamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


class SyncRuns:
    def __init__(self, database):
        database = Path(database)
        self.history_database = database
        self.database = database.with_name(database.stem + '.sync.db')
        self.logs = database.parent / 'sync-logs'

    def connect(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.database, timeout=5)
        con.row_factory = sqlite3.Row
        con.execute('''CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, started_at TEXT NOT NULL,
            finished_at TEXT, status TEXT NOT NULL, result TEXT)''')
        return con

    def begin(self, source):
        run_id = str(uuid.uuid4())
        with self.connect() as con:
            con.execute('INSERT INTO runs(id,source,started_at,status) VALUES(?,?,?,?)',
                        (run_id, source, stamp(), 'running'))
        con.close()
        return run_id

    def finish(self, run_id, result):
        with self.connect() as con:
            con.execute('UPDATE runs SET finished_at=?,status=?,result=? WHERE id=?',
                        (stamp(), result['status'], json.dumps(result, ensure_ascii=False), run_id))
        con.close()

    def recent(self, page=0, page_size=8):
        page, page_size = int(page), int(page_size)
        if page < 0 or not 1 <= page_size <= 50:
            raise ValueError('Некорректная страница запусков')
        # A free OS lock proves no refresh owns an unfinished record, including
        # after a crash. No PID guessing, stale timeout, or lock-file deletion.
        with index_lock(self.database) as acquired:
            if acquired:
                with self.connect() as con:
                    con.execute("UPDATE runs SET status='interrupted',finished_at=? WHERE status='running'", (stamp(),))
                con.close()
        con = self.connect()
        try:
            rows = [dict(row) for row in con.execute('SELECT * FROM runs ORDER BY rowid DESC')]
        finally:
            con.close()
        for row in rows:
            row['result'] = json.loads(row['result']) if row['result'] else None
        scheduled_log = self.tail(self.database.parent / 'scheduled-index.log')
        known = {r['started_at'] for r in rows if r['source'] == 'scheduled'}
        known_ends = {r['finished_at'] for r in rows if r['source'] == 'scheduled'}
        rows.extend(r for r in self.legacy_runs(scheduled_log)
                    if r['started_at'] not in known and r['finished_at'] not in known_ends)
        rows.extend(self.archived_runs(rows))
        rows.sort(key=lambda r:datetime.fromisoformat(r['started_at']).timestamp(), reverse=True)
        total = len(rows)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages - 1)
        active = next((r['id'] for r in rows if r['status'] == 'running' and not r.get('legacy')), None)
        visible = rows[page * page_size:(page + 1) * page_size]
        # Lists carry compact counters; the selected run has the full result/log.
        for row in visible:
            result = row.get('result') or {}
            row['result'] = {key:result[key] for key in ('timings','error') if key in result}
            for key in ('import','vectors'):
                if key in result:
                    row['result'][key] = {k:result[key][k] for k in ('messages_added','units_added','errors','source_errors') if k in result[key]}
            row.pop('log', None)
        return {'runs': visible, 'active': active, 'total':total, 'page':page,
                'page_size':page_size, 'page_count':pages, 'scheduled_log': scheduled_log}

    def archived_runs(self, recorded=()):
        if not self.history_database.exists():
            return []
        history_path = self.history_database.resolve()
        import_prefix = str(history_path)+':import:'
        con = sqlite3.connect(history_path.as_uri()+'?mode=ro',uri=True,timeout=3)
        con.row_factory = sqlite3.Row
        try:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone():
                return []
            # Refresh history begins at the first structured run. Earlier import
            # records survive in SQLite even though the text log kept 10 lines.
            cutoff = min((datetime.fromisoformat(r['started_at']).timestamp() for r in recorded if not r.get('legacy')),default=float('inf'))
            known = {datetime.fromisoformat(r['started_at']).timestamp() for r in recorded}
            rows = []
            for row in con.execute('SELECT * FROM runs ORDER BY id DESC'):
                started = datetime.fromisoformat(row['started_at']).timestamp()
                if started >= cutoff or started in known:
                    continue
                stats = json.loads(row['stats_json'])
                result = {'status':row['status'], 'import':stats,
                          'timings':{'import_seconds':stats.get('elapsed_seconds',0)}}
                rows.append(dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL,import_prefix+str(row['id']))),
                                 source='archive',started_at=row['started_at'],finished_at=row['finished_at'],
                                 status='interrupted' if row['status']=='running' else row['status'],
                                 result=result,legacy=True,legacy_kind='import'))
            return rows
        finally:
            con.close()

    @staticmethod
    def legacy_runs(text):
        rows, starts = [], {}
        for line in text.splitlines():
            parts = line.split(' | ')
            if len(parts) < 2:
                continue
            when, action = parts[:2]
            if action == 'старт':
                starts[when] = line
                continue
            if not (action.startswith('итог=') or action.startswith('пропуск=')):
                continue
            started = next((p[6:] for p in parts if p.startswith('старт=')), when)
            result = {'status':action[5:] if action.startswith('итог=') else 'outside_window'}
            duration = next((p for p in parts[2:] if re.fullmatch(r'\d+\.\d+ с',p)), None)
            if duration:
                result['timings'] = {'total_seconds':float(duration[:-2])}
            for label, key, count in [('импорт','import','messages_added'),('векторы','vectors','units_added')]:
                match = re.search(r'(?:^| \| )'+label+r'=(\d+)',line)
                if match:
                    result[key] = {count:int(match[1])}
            log = '\n'.join(filter(None,[starts.pop(started,None),line]))
            rows.append(dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL,line)),source='scheduled',
                             started_at=started,finished_at=when,status=result['status'],result=result,
                             legacy=True,log='Старый журнал: сохранён краткий итог запуска.\n\n'+log))
        return rows

    @staticmethod
    def tail(path, limit=131072):
        if not path.exists():
            return ''
        with path.open('rb') as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - limit))
            data = stream.read(limit)
        text = data.decode('utf-8', errors='replace')
        return ('… Показан конец журнала …\n' + text.partition('\n')[2]) if size > limit else text

    def detail(self, run_id):
        run_id = str(uuid.UUID(run_id))
        con = self.connect()
        try:
            row = con.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
        finally:
            con.close()
        if not row:
            for legacy in self.legacy_runs(self.tail(self.database.parent / 'scheduled-index.log')):
                if legacy['id'] == run_id:
                    return legacy
            for archived in self.archived_runs():
                if archived['id'] == run_id:
                    stats = archived['result']['import']
                    archived['log'] = ('Архив импорта из SQLite. Полный лог синка и результат векторизации для этого запуска не сохранялись.\n\n'
                                       f"Начало: {archived['started_at']}\nКонец: {archived['finished_at'] or 'не записан'}\n"
                                       f"Добавлено записей: {stats.get('messages_added',0)}\nОшибок: {stats.get('errors',0)}\n"
                                       f"Время импорта: {stats.get('elapsed_seconds',0)} с\n\n"
                                       +json.dumps(stats,ensure_ascii=False,indent=2))
                    return archived
            raise LookupError('Запуск синхронизации не найден')
        result = dict(row)
        result['result'] = json.loads(result['result']) if result['result'] else None
        result['log'] = self.tail(self.logs / (run_id + '.log'))
        return result


def recorded_refresh(config, operation, max_seconds, progress, scheduled_log, source, on_start=None):
    store = SyncRuns(config['database'])
    with index_lock(store.database) as acquired:
        if not acquired:
            active = store.recent()['active']
            if on_start:
                on_start(False, active)
            return {'status': 'already_running', 'active': active}
        # Reconcile runs left behind by a previous process while holding the lock.
        with store.connect() as con:
            con.execute("UPDATE runs SET status='interrupted',finished_at=? WHERE status='running'", (stamp(),))
        con.close()
        run_id = store.begin(source)
        started = time.monotonic()
        result = {'status': 'error'}
        try:
            store.logs.mkdir(parents=True, exist_ok=True)
            with (store.logs / (run_id + '.log')).open('a', encoding='utf-8', buffering=1) as log:
                def write(text):
                    log.write(text + '\n')
                reporter = RefreshReporter(write)
                if on_start:
                    on_start(True, run_id)
                def report(event):
                    reporter(event)
                    if progress:
                        progress(event)
                try:
                    result = operation(config, max_seconds, report, scheduled_log)
                    reporter.finish(result)
                except BaseException as exc:
                    result = {'status': 'error', 'error': str(exc)}
                    write(traceback.format_exc())
                    raise
        except BaseException as exc:
            result = {'status':'error','error':str(exc)}
            raise
        finally:
            result.setdefault('timings', {})['total_seconds'] = round(time.monotonic() - started, 2)
            store.finish(run_id, result)
        return result


class SyncController:
    def __init__(self, config):
        self.config = config
        self.store = SyncRuns(config['database'])
        self.thread = None
        self.guard = threading.Lock()

    def start(self):
        with self.guard:
            if self.thread and self.thread.is_alive():
                return False, self.store.recent()['active']
            ready = threading.Event()
            outcome = []
            failures = []
            def started(acquired, run_id):
                outcome.extend((acquired, run_id))
                ready.set()
            def work():
                try:
                    from .refresh import refresh
                    refresh(self.config, source='ui', on_start=started)
                except Exception as exc:
                    # The traceback belongs to this run's log, not server.log.
                    if not ready.is_set():
                        failures.append(str(exc))
                        ready.set()
            self.thread = threading.Thread(target=work, name='ui-sync')
            self.thread.start()
            if not ready.wait(5):
                raise RuntimeError('Синхронизация запускается. Обнови список через несколько секунд.')
            if failures:
                raise RuntimeError('Не удалось запустить синхронизацию: '+failures[0])
            return tuple(outcome)
