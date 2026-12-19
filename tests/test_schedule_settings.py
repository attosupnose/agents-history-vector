import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.agents_hub.night_schedule import admission, next_boundary
from scripts.agents_hub.schedule_settings import settings


class ScheduleSettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'config.json'
        self.path.write_text('{"port": 9876}')
        self.config = {'config_path': str(self.path)}
        self.payload = dict(operation='install', start_hour=5, end_hour=8, timezone='local')

    @patch('scripts.agents_hub.schedule_settings.schedule')
    def test_apply_and_remove(self, task):
        task.return_value = {'installed': True}
        result = settings(self.config, self.payload)
        self.assertTrue(result['installed'])
        self.assertEqual(result['timezone'], 'local')
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw['port'], 9876)
        self.assertEqual(raw['schedule_window']['start_hour'], 5)
        self.assertNotIn('+', next_boundary(raw))
        task.return_value = {'removed': True}
        self.assertFalse(settings(self.config, {'operation':'remove'})['installed'])

    @patch('scripts.agents_hub.schedule_settings.schedule')
    def test_reject_unexpected_fields_and_rollback(self, task):
        for changes in [{'start_hour':False}, {'end_hour':4}, {'timezone':'other'},
                        {'config_path':'elsewhere'}, {'operation':'run'}]:
            with self.assertRaises(ValueError):
                settings(self.config, {**self.payload, **changes})
        task.assert_not_called()
        task.side_effect = RuntimeError('denied')
        with self.assertRaises(RuntimeError):
            settings(self.config, self.payload)
        self.assertEqual(self.path.read_text(), '{"port": 9876}')
        self.assertNotIn('schedule_window', self.config)

    def test_utc_default(self):
        now = datetime(2026,1,1,6,59,tzinfo=timezone.utc)
        self.assertEqual(admission({}, now)['remaining_seconds'],60)
        self.assertEqual(next_boundary({}, now),'2026-01-02T03:00:00+00:00')
