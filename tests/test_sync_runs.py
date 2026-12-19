import json
import sqlite3
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.agents_hub.ingest import index_lock
from scripts.agents_hub.refresh import refresh
from scripts.agents_hub.sync_runs import SyncController, SyncRuns
from scripts.agents_hub.web import Handler


class SyncRunsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = {'database': str(self.root / 'history.db')}
        self.store = SyncRuns(self.config['database'])

    def tearDown(self):
        self.temp.cleanup()

    def fake_import(self, config, max_seconds, progress):
        progress({'status':'checking_local', 'source':'local-codex', 'machine':'local', 'agent':'codex'})
        return {'status':'completed', 'messages_added':3, 'errors':0}

    def test_manual_and_scheduled_refresh_persist_separate_logs_and_results(self):
        with patch('scripts.agents_hub.refresh.ingest',side_effect=self.fake_import), \
             patch('scripts.agents_hub.vectors.index_vectors',return_value={'status':'completed','units_added':2}), \
             patch('scripts.agents_hub.refresh.admission',return_value={'allowed':True,'remaining_seconds':240}):
            refresh(self.config)
            refresh(self.config,scheduled_log=self.root / 'scheduled-index.log')
        history = SyncRuns(self.config['database']).recent()
        self.assertEqual(len(history['runs']),2)
        self.assertEqual({r['source'] for r in history['runs']},{'cli','scheduled'})
        self.assertIsNone(history['active'])
        for run in history['runs']:
            self.assertEqual(run['status'],'completed')
            self.assertEqual(run['result']['import']['messages_added'],3)
            self.assertTrue(run['finished_at'])
            self.assertIn('проверка файлов',self.store.detail(run['id'])['log'])
        self.assertIn('итог=completed',history['scheduled_log'])
        self.assertFalse(Path(self.config['database']).exists())
        self.assertFalse((self.root/'server.log').exists())

    def test_error_is_in_own_log_and_history_then_lock_is_released(self):
        with patch('scripts.agents_hub.refresh.ingest',side_effect=RuntimeError('broken source')):
            with self.assertRaisesRegex(RuntimeError,'broken source'):
                refresh(self.config)
        run = self.store.recent()['runs'][0]
        self.assertEqual(run['status'],'error')
        self.assertIn('RuntimeError: broken source',self.store.detail(run['id'])['log'])
        with index_lock(self.store.database) as acquired:
            self.assertTrue(acquired)

    def test_daytime_scheduled_skip_is_visible_without_import(self):
        with patch('scripts.agents_hub.refresh.admission',return_value={'allowed':False,'remaining_seconds':0,'window':'03–07'}), \
             patch('scripts.agents_hub.refresh.ingest') as importer:
            refresh(self.config,scheduled_log=self.root/'scheduled-index.log')
        importer.assert_not_called()
        self.assertEqual(self.store.recent()['runs'][0]['status'],'outside_window')

    def test_history_reconciles_crashed_run_only_with_free_lock(self):
        run_id = self.store.begin('cli')
        with index_lock(self.store.database):
            self.assertEqual(self.store.recent()['active'],run_id)
        self.assertEqual(self.store.recent()['runs'][0]['status'],'interrupted')

    def test_existing_scheduled_history_is_visible_with_readable_log(self):
        (self.root/'scheduled-index.log').write_text(
            '2026-10-25T06:55:01+03:00 | старт | PID=42\n'
            '2026-10-25T06:55:06+03:00 | итог=completed | старт=2026-10-25T06:55:01+03:00 | 4.97 с | импорт=3 (4.94 с) | векторы=2 (0.03 с)\n'
            '2026-10-25T07:00:01+03:00 | пропуск=вне ночного окна | 03:00–07:00 МСК\n',encoding='utf-8')
        rows = self.store.recent()['runs']
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['status'],'outside_window')
        self.assertEqual(rows[1]['result']['import']['messages_added'],3)
        self.assertEqual(rows[1]['result']['timings']['total_seconds'],4.97)
        self.assertIn('PID=42',self.store.detail(rows[1]['id'])['log'])

    def test_busy_refresh_does_not_overlap_import_or_add_phantom_run(self):
        run_id = self.store.begin('scheduled')
        with index_lock(self.store.database), patch('scripts.agents_hub.refresh.ingest') as importer:
            result = refresh(self.config)
            self.assertEqual(result,{'status':'already_running','active':run_id})
            importer.assert_not_called()
            self.assertEqual(len(self.store.recent()['runs']),1)

    def test_paging_restores_old_dates_without_duplicate_current_import_or_writes(self):
        con=sqlite3.connect(self.config['database'])
        con.execute('CREATE TABLE runs(id INTEGER PRIMARY KEY,started_at TEXT,finished_at TEXT,status TEXT,stats_json TEXT)')
        for i,when in enumerate(['2026-10-13T01:00:00+00:00','2026-10-24T01:00:00+00:00','2026-10-25T14:36:59+00:00'],1):
            con.execute('INSERT INTO runs VALUES(?,?,?,?,?)',(i,when,when,'completed',json.dumps({'messages_added':i,'elapsed_seconds':2})))
        con.commit();con.close()
        before=Path(self.config['database']).read_bytes()
        with patch('scripts.agents_hub.sync_runs.stamp',return_value='2026-10-25T17:36:59+03:00'):
            run_id=self.store.begin('ui')
            self.store.finish(run_id,{'status':'completed','import':{'run_id':3,'messages_added':3}})
        pages=[self.store.recent(page,1) for page in range(3)]
        self.assertTrue(all(p['total']==3 and p['page_count']==3 for p in pages))
        self.assertEqual([p['runs'][0]['started_at'][:10] for p in pages],['2026-10-25','2026-10-24','2026-10-13'])
        self.assertEqual(pages[0]['runs'][0]['id'],run_id)
        oldest=pages[-1]['runs'][0]
        self.assertEqual(oldest['source'],'archive')
        self.assertNotIn('vectors',oldest['result'])
        self.assertIn('не сохранялись',self.store.detail(oldest['id'])['log'])
        self.assertEqual(self.store.recent(999,1)['page'],2)
        with self.assertRaises(ValueError):self.store.recent(-1)
        with self.assertRaises(ValueError):self.store.recent(0,0)
        self.assertEqual(Path(self.config['database']).read_bytes(),before)

    def test_details_validate_ids_and_limit_large_logs(self):
        run_id = self.store.begin('ui')
        self.store.logs.mkdir()
        (self.store.logs/(run_id+'.log')).write_text('строка\n'*40000+'Конец',encoding='utf-8')
        log = self.store.detail(run_id)['log']
        self.assertIn('Показан конец журнала',log)
        self.assertTrue(log.endswith('Конец'))
        self.assertLess(len(log.encode('utf-8')),132000)
        with self.assertRaises(ValueError):
            self.store.detail('../../server')
        with self.assertRaises(LookupError):
            self.store.detail('00000000-0000-0000-0000-000000000000')

    def test_log_open_failure_marks_run_failed_and_reports_startup_error(self):
        self.store.logs.write_text('blocking file',encoding='utf-8')
        controller = SyncController(self.config)
        with self.assertRaisesRegex(RuntimeError,'Не удалось запустить'):
            controller.start()
        controller.thread.join(3)
        run = self.store.recent()['runs'][0]
        self.assertEqual(run['status'],'error')
        self.assertTrue(run['result']['error'])

    def test_http_background_start_poll_duplicate_log_and_origin_rejection(self):
        controller = SyncController(self.config)
        server = ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,database=self.config['database']))
        server.sync_controller = controller
        thread = threading.Thread(target=server.serve_forever)
        entered, release = threading.Event(), threading.Event()
        def slow_import(config,max_seconds,progress):
            entered.set()
            if not release.wait(10):
                raise RuntimeError('test release timeout')
            return self.fake_import(config,max_seconds,progress)
        thread.start()
        base = 'http://127.0.0.1:'+str(server.server_port)
        def start(headers=None):
            return urlopen(Request(base+'/api/sync',data=b'{}',headers=headers or {'Content-Type':'application/json'}),timeout=8)
        try:
            with patch('scripts.agents_hub.refresh.ingest',side_effect=slow_import), \
                 patch('scripts.agents_hub.vectors.index_vectors',return_value={'status':'completed','units_added':0}):
                with self.assertRaises(HTTPError) as bad_origin:
                    start({'Content-Type':'application/json','Origin':'https://example.org'})
                self.assertEqual(bad_origin.exception.code,403)
                self.assertIsNone(controller.thread)
                with start() as response:
                    self.assertEqual(response.status,202)
                    run_id = json.load(response)['id']
                self.assertTrue(entered.wait(3))
                with urlopen(base+'/api/sync',timeout=5) as response:
                    self.assertEqual(json.load(response)['active'],run_id)
                with self.assertRaises(HTTPError) as duplicate:
                    start()
                self.assertEqual(duplicate.exception.code,409)
                release.set()
                controller.thread.join(5)
                self.assertFalse(controller.thread.is_alive())
                with urlopen(base+'/api/sync?id='+run_id,timeout=5) as response:
                    detail = json.load(response)
                self.assertEqual(detail['status'],'completed')
                self.assertIn('проверка файлов',detail['log'])
                for asset in ('sync.js','sync.css','favicon.svg'):
                    with urlopen(base+'/'+asset,timeout=5) as response:
                        self.assertEqual(response.status,200)
        finally:
            release.set()
            if controller.thread:
                controller.thread.join(5)
            server.shutdown()
            server.server_close()
            thread.join(5)
