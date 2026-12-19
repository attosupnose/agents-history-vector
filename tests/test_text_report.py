import io
import unittest
from unittest.mock import patch

from scripts.agents_hub.__main__ import main
from scripts.agents_hub.text_report import RefreshReporter


class TextReportTest(unittest.TestCase):
    def test_machine_summary_skips_errors_and_shared_vector_time(self):
        lines=[];report=RefreshReporter(lines.append)
        for agent in ('codex','claude'):
            report(dict(machine='remote',agent=agent,status='skipped',reason='ВМ test-vm: paused'))
        self.assertEqual(sum('remote: пропуск' in line for line in lines),1)
        report(dict(machine='archive',status='unavailable',error='Нет SSH-соединения'))
        report(dict(file='bad.jsonl',error='PermissionError'))
        report.finish(dict(status='paused',timings=dict(import_seconds=10,vector_seconds=5,total_seconds=15),
            **{'import':dict(messages_added=7,source_errors=1,source_skips=2,source_results=[
                dict(source='local-codex',machine='local',agent='codex',new_files=2,changed_files=1,messages_added=7,elapsed_seconds=3)])},
            vectors=dict(device='cuda',messages_added=9,units_added=25,machine_results=[dict(machine='local',messages_added=9,units_added=25)])))
        text='\n'.join(lines)
        for expected in ('новых 2, изменено 1','записей: 7','Чтение: 3.00 с','сообщений 9, векторов 25','15.00 с','на паузе','ОШИБКА','Время общее для всех машин'):
            self.assertIn(expected,text)
        self.assertNotIn('{',text)

    def test_cli_text_and_default_json_are_separate(self):
        result=dict(status='completed',timings=dict(total_seconds=1),**{'import':dict(status='completed')},vectors=dict(idle=True))
        for flag,is_json in [([],True),(['--text'],False)]:
            with patch('sys.argv',['scripts.agents_hub','refresh',*flag]),patch('scripts.agents_hub.__main__.load_config',return_value={}),patch('scripts.agents_hub.refresh.refresh',return_value=result),patch('sys.stdout',new_callable=io.StringIO) as output:
                self.assertEqual(main(),0)
                text=output.getvalue()
            self.assertEqual(text.lstrip().startswith('{'),is_json)
            if not is_json:self.assertIn('Модель не загружалась',text)

    def test_busy_run_does_not_claim_success(self):
        lines=[];report=RefreshReporter(lines.append)
        report.finish(dict(status='already_running'))
        self.assertIn('другое обновление уже выполняется',lines[-1])
