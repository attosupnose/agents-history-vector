import json,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from scripts.agents_hub.refresh import log_line,refresh
from scripts.agents_hub.scheduler import schedule
from scripts.agents_hub.night_schedule import admission,next_boundary

class RefreshTest(unittest.TestCase):
    def test_text_sync_without_downloaded_model(self):
        with tempfile.TemporaryDirectory() as folder:
            config = dict(database=str(Path(folder)/'test.db'),sources=[],
                          vectors=dict(require_local_model=True))
            with patch('scripts.agents_hub.vectors.index_vectors') as vectors:
                result = refresh(config)
            self.assertEqual(result['vectors']['status'], 'model_missing')
            self.assertEqual(result['status'], 'completed')
            vectors.assert_not_called()

    def test_window_is_utc_and_boundaries_are_exclusive_at_seven(self):
        for utc_hour,minute,allowed in [(23,59,False),(2,59,False),(3,0,True),(6,59,True),(7,0,False),(18,0,False)]:
            value=admission({},datetime(2026,10,16,utc_hour,minute,tzinfo=timezone.utc))
            self.assertEqual(value['allowed'],allowed)
        self.assertTrue(next_boundary({},datetime(2026,10,16,18,tzinfo=timezone.utc)).endswith('T03:00:00+00:00'))
        self.assertTrue(next_boundary({},datetime(2026,10,16,18,tzinfo=timezone.utc)).startswith('2026-10-17'))

    def test_daytime_scheduled_run_does_not_import_or_load_vectors(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'task.log'
            with patch('scripts.agents_hub.refresh.admission',return_value=dict(allowed=False,window='03:00–07:00 UTC',remaining_seconds=0)),patch('scripts.agents_hub.refresh.ingest') as importer,patch('scripts.agents_hub.vectors.index_vectors') as vectors:
                result=refresh({},scheduled_log=path)
            self.assertEqual(result['status'],'outside_window');importer.assert_not_called();vectors.assert_not_called()
            self.assertEqual(len(path.read_text(encoding='utf-8').splitlines()),1)
            self.assertIn('пропуск=',path.read_text(encoding='utf-8'))

    def test_manual_run_bypasses_window_and_boundary_stops_vector_start(self):
        permitted=dict(allowed=True,window='03:00–07:00 UTC',remaining_seconds=30)
        denied=dict(allowed=False,window='03:00–07:00 UTC',remaining_seconds=0)
        with patch('scripts.agents_hub.refresh.admission') as gate,patch('scripts.agents_hub.refresh.ingest',return_value=dict(status='completed')) as importer,patch('scripts.agents_hub.vectors.index_vectors',return_value=dict(status='completed')) as vectors:
            refresh({})
            gate.assert_not_called();importer.assert_called_once();vectors.assert_called_once()
        with tempfile.TemporaryDirectory() as temp:
            with patch('scripts.agents_hub.refresh.admission',side_effect=[permitted,denied]),patch('scripts.agents_hub.refresh.ingest',return_value=dict(status='completed')) as importer,patch('scripts.agents_hub.vectors.index_vectors') as vectors:
                result=refresh({},scheduled_log=Path(temp)/'task.log')
            self.assertGreaterEqual(result['timings']['import_seconds'],0)
            self.assertEqual(importer.call_args.kwargs['max_seconds'],30);vectors.assert_not_called()

    def test_bounded_one_line_log_and_crash_start_record(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'task.log'
            path.write_text('old verbose output\n'*10000)
            for i in range(18):log_line(path,f'2026-10-15T10:00:{i:02d} | entry={i}')
            rows=path.read_text(encoding='utf-8').splitlines()
            self.assertEqual(len(rows),10);self.assertIn('entry=8',rows[0]);self.assertIn('entry=17',rows[-1])
    def test_refresh_logs_start_end_timing_and_error(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'task.log'
            with patch('scripts.agents_hub.refresh.admission',return_value=dict(allowed=True,remaining_seconds=14400)),patch('scripts.agents_hub.refresh.ingest',return_value=dict(status='completed',messages_added=0,errors=0)),patch('scripts.agents_hub.vectors.index_vectors',return_value=dict(status='completed',idle=True,units_added=0)):
                refresh({},scheduled_log=path)
            text=path.read_text(encoding='utf-8');self.assertEqual(len(text.splitlines()),2)
            self.assertIn('итог=completed',text);self.assertIn('модель не загружалась',text);self.assertIn('старт=',text)
            with patch('scripts.agents_hub.refresh.admission',return_value=dict(allowed=True,remaining_seconds=14400)),patch('scripts.agents_hub.refresh.ingest',side_effect=RuntimeError('bad source')):
                with self.assertRaises(RuntimeError):refresh({},scheduled_log=path)
            self.assertIn('итог=error',path.read_text(encoding='utf-8'));self.assertIn('bad source',path.read_text(encoding='utf-8'))
    def test_scheduler_selects_pythonw_and_log_in_description(self):
        with patch('scripts.agents_hub.scheduler.subprocess.run') as run:
            run.return_value.returncode=0;run.return_value.stdout='{"installed":true}';run.return_value.stderr=''
            result=schedule({'config_path':'E:/Logs/config.json','schedule_minutes':5},'install')
        script=run.call_args.args[0][-1]
        self.assertIn('-m scripts --config',script)
        self.assertIn(str(Path(__file__).resolve().parents[1]/'scripts'/'refresh.ps1'),script)
        self.assertTrue(result['installed']);self.assertIn('pythonw.exe',script)
        self.assertIn('--scheduled-log',script);self.assertNotIn('--log-file',script)
        self.assertIn('Последние 10 строк',script);self.assertIn('scheduled-index.log',script)
        self.assertIn('-Daily',script);self.assertIn('--max-seconds 14400',script)
        self.assertNotIn('-RepetitionInterval',script);self.assertNotIn('$trigger.Repetition',script)
        self.assertIn('-Minutes 245',script);self.assertNotIn('-StartWhenAvailable',script)
        self.assertIn('03:00 UTC',script);self.assertIn('07:00',script);self.assertIn('+00:00',script)

    def test_single_nightly_run_uses_remaining_window_and_stops_when_queue_done(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch('scripts.agents_hub.refresh.admission',return_value=dict(allowed=True,remaining_seconds=10000)), \
                 patch('scripts.agents_hub.refresh.ingest',return_value=dict(status='completed',messages_added=0)) as importer, \
                 patch('scripts.agents_hub.vectors.index_vectors',return_value=dict(status='completed',idle=True,units_added=0)) as vectors:
                result=refresh({},max_seconds=14400,scheduled_log=Path(temp)/'scheduled.log')
            self.assertEqual(result['status'],'completed')
            importer.assert_called_once();vectors.assert_called_once()
            self.assertEqual(importer.call_args.kwargs['max_seconds'],10000)
            self.assertLessEqual(vectors.call_args.args[1],10000)
