import json
import time
from datetime import datetime
from pathlib import Path

from .search import status


def monitor(database, log=None, seconds=1800, interval=5):
    handle=None
    if log:
        Path(log).parent.mkdir(parents=True,exist_ok=True)
        handle=Path(log).open('a',encoding='utf-8',buffering=1)
    def write(line):
        print(line,flush=True)
        if handle:
            handle.write(line+'\n')
    write('История агентов — ход импорта. Ctrl+C закрывает только монитор.')
    started=time.monotonic()
    try:
        while not seconds or time.monotonic()-started<seconds:
            try:
                data=status(database); counts=data['counts']; run=data['last_run'] or {}
                labels={'running':'ИМПОРТ','completed':'ГОТОВО','paused':'ПРОДОЛЖЕНИЕ ПО РАСПИСАНИЮ','failed':'ОШИБКА','interrupted':'ПРЕРВАН'}
                state=labels.get(run.get('status'),'ОЖИДАНИЕ')
                write(f"{datetime.now():%H:%M:%S}  {state:<27}  сообщений {counts['messages']:,}  сессий {counts['sessions']:,}  файлов {counts['files']:,}  пропущено {counts['import_errors']}  запуск #{run.get('id','—')}")
            except Exception as exc:
                write(f"{datetime.now():%H:%M:%S}  Статус недоступен: {type(exc).__name__}")
            time.sleep(max(1,interval))
    except KeyboardInterrupt:
        write('Монитор остановлен. Планировщик продолжает работать.')
    finally:
        if handle:
            handle.close()
