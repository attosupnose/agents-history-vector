"""Refresh orchestration with a bounded, single-line scheduled history."""
import json,os,time
from datetime import datetime
from pathlib import Path
from .ingest import ingest
from .night_schedule import admission

def log_line(path,text):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    # Read only the last 64 KiB, including when replacing the old verbose log.
    lines=[]
    if path.exists():
        with path.open('rb') as source:
            source.seek(max(0,path.stat().st_size-65536));tail=source.read()
        for line in tail.decode('utf-8',errors='replace').splitlines():
            if line[:4].isdigit() and ' | ' in line:lines.append(line)
    lines=(lines+[text.replace('\n',' ').replace('\r',' ')])[-10:]
    temporary=path.with_name(path.name+'.'+str(os.getpid())+'.tmp')
    temporary.write_text('\n'.join(lines)+'\n',encoding='utf-8');temporary.replace(path)

def refresh(config,max_seconds=240,progress=None,scheduled_log=None,source=None,on_start=None):
    if max_seconds<=0:raise ValueError('refresh требует положительного max-seconds')
    if config.get('database'):
        from .sync_runs import recorded_refresh
        return recorded_refresh(config,_refresh,max_seconds,progress,scheduled_log,
                                source or ('scheduled' if scheduled_log else 'cli'),on_start)
    return _refresh(config,max_seconds,progress,scheduled_log)


def _refresh(config,max_seconds=240,progress=None,scheduled_log=None):
    if max_seconds<=0:raise ValueError('refresh требует положительного max-seconds')
    if scheduled_log:
        permitted=admission(config)
        if not permitted['allowed'] or permitted['remaining_seconds']<6:
            stamp=datetime.now().astimezone().isoformat(timespec='seconds')
            log_line(scheduled_log,stamp+' | пропуск=вне ночного окна | '+permitted['window'])
            return dict(status='outside_window',window=permitted['window'])
        max_seconds=min(max_seconds,permitted['remaining_seconds'])
    started=time.monotonic();stamp=datetime.now().astimezone().isoformat(timespec='seconds')
    result={'timings':{}};state='running'
    if scheduled_log:log_line(scheduled_log,stamp+' | старт | PID='+str(os.getpid()))
    try:
        phase=time.monotonic()
        result['import']=ingest(config,max_seconds=max_seconds,progress=progress)
        result['timings']['import_seconds']=round(time.monotonic()-phase,2)
        if result['import']['status']=='already_running':
            state='already_running';return result
        remaining=int(max_seconds-(time.monotonic()-started))
        if scheduled_log:
            permitted=admission(config)
            remaining=min(remaining,permitted['remaining_seconds']) if permitted['allowed'] else 0
        needs_model = config.get('vectors', {}).get('require_local_model', False)
        if needs_model and not any((Path(config['database']).parent / 'models').rglob('*.onnx')):
            result['vectors'] = dict(status='model_missing', units_added=0)
            if progress:
                progress(dict(stage='vectors', status='model_missing'))
        elif remaining>5:
            from .vectors import index_vectors
            if progress:progress(dict(stage='vectors',status='starting',device=config.get('vectors',{}).get('device','cpu')))
            phase=time.monotonic()
            result['vectors']=index_vectors(config,remaining,progress)
            result['timings']['vector_seconds']=round(time.monotonic()-phase,2)
        state='paused' if remaining<=5 or result['import']['status']=='paused' or result.get('vectors',{}).get('status')=='paused' else 'completed'
        return result
    except BaseException as exc:
        state='error';result['error']=str(exc);raise
    finally:
        elapsed=round(time.monotonic()-started,2)
        result['status']=state
        result['timings']['total_seconds']=elapsed
        if scheduled_log:
            imported=result.get('import',{});vectors=result.get('vectors',{})
            end=datetime.now().astimezone().isoformat(timespec='seconds')
            detail=f"{end} | итог={state} | старт={stamp} | {elapsed:.2f} с | импорт={imported.get('messages_added',0)} ({result['timings'].get('import_seconds',0):.2f} с) | векторы={vectors.get('units_added',0)} ({result['timings'].get('vector_seconds',0):.2f} с) | ошибок={imported.get('errors',0)} | источники={imported.get('source_errors',0)} ошибок"
            if imported.get('source_skips'):detail+=f" | пропущено источников={imported['source_skips']}"
            if vectors and not vectors.get('idle'):detail+=f" | {vectors.get('device','?')} | модель={vectors.get('model_seconds',0):.2f} с | подготовка={vectors.get('selection_seconds',0):.2f} с | расчёт={vectors.get('embedding_seconds',0):.2f} с | SQLite={vectors.get('database_seconds',0):.2f} с | счётчики={vectors.get('coverage_seconds',0):.2f} с"
            if vectors.get('idle'):detail+=' | очередь пуста, модель не загружалась'
            if 'error' in result:detail+=' | '+result['error'][:250]
            log_line(scheduled_log,detail)
