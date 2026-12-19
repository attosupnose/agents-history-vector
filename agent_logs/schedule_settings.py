"""Only the schedule window can be changed through the local UI."""
import json
import os
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile

from .night_schedule import window_hours, zone
from .scheduler import schedule

_lock = threading.Lock()


def settings(config, payload=None):
    if not config or os.name != 'nt':
        if payload is not None:
            raise RuntimeError('Windows scheduler unavailable')
        return {'supported': False}
    with _lock:
        path = Path(config['config_path'])
        original = path.read_bytes()
        raw = json.loads(original.decode('utf-8-sig'))
        current = dict(config, schedule_window=raw.get('schedule_window', {}))
        operation = 'status'
        if payload is not None:
            operation = payload.get('operation')
            if operation == 'install':
                if set(payload) != {'operation', 'start_hour', 'end_hour', 'timezone'}:
                    raise ValueError('Expected start_hour, end_hour and timezone')
                current['schedule_window'] = {k:v for k,v in payload.items() if k != 'operation'}
            elif payload != {'operation':'remove'}:
                raise ValueError('Invalid schedule request')
        start, end = window_hours(current)
        timezone = zone(current)
        if operation == 'install':
            raw['schedule_window'] = current['schedule_window']
            with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
                temp = Path(pending.name)
                pending.write((json.dumps(raw, ensure_ascii=False, indent=2)+'\n').encode())
            try:
                if path.read_bytes() != original:
                    raise RuntimeError('Configuration changed. Reload and retry.')
                temp.replace(path)
                try:
                    result = schedule(current, operation)
                except Exception:
                    temp.write_bytes(original)
                    temp.replace(path)
                    raise
                config['schedule_window'] = current['schedule_window']
            finally:
                temp.unlink(missing_ok=True)
        else:
            result = schedule(current, operation)
        return dict(supported=True, installed=result.get('installed',False),
                    start_hour=start, end_hour=end, timezone=timezone)
