import json
import os
import re
import time
from pathlib import Path

AGENTS=('codex','claude','zcode')


def normalize_sources(config,base):
    specs=[]
    if 'agents' in config:
        for agent,settings in config['agents'].items():
            if agent not in AGENTS:raise ValueError('Неизвестный адаптер: '+agent)
            for entry in settings.get('sources',[]):specs.append(dict(entry,agent=agent))
    else:
        specs.append(dict(id='local-codex',agent='codex',type='local',paths=config.get('sources',[])))
        if config.get('claude'):specs.append(dict(id='local-claude',agent='claude',type='local',paths=config['claude'].get('sources',[])))
        if config.get('zcode'):
            specs.append(dict(id='local-zcode',agent='zcode',type='local',database=config['zcode'].get('database',''),paths=config['zcode'].get('rollout_sources',[])))
    ids=set()
    for spec in specs:
        agent=spec['agent'];spec.setdefault('type','local');spec.setdefault('machine','local')
        spec.setdefault('id',agent+'-'+str(len(ids)))
        for key in ('id','machine'):
            if not isinstance(spec[key],str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',spec[key]):
                raise ValueError('Некорректная метка источника/ПК')
        if spec['id'] in ids:raise ValueError('Повторяющийся id источника: '+spec['id'])
        ids.add(spec['id'])
        spec.setdefault('namespace','' if spec['machine']=='local' else spec['machine'])
        if spec['namespace'] and not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',spec['namespace']):raise ValueError('Некорректный namespace')
        spec.setdefault('enabled',True)
        if spec['type'] not in ('local','ssh'):raise ValueError('Неизвестный транспорт')
        if not isinstance(spec.get('paths',[]),list):raise ValueError('paths должен быть списком папок/файлов')
        for value in spec.get('paths',[])+([spec['database']] if spec.get('database') else []):
            if not isinstance(value,str) or not value or len(value)>4096:raise ValueError('Некорректный путь источника')
        if spec['type']=='local':
            def resolve(value):
                p=Path(os.path.expandvars(value)).expanduser()
                return str((base/p).resolve() if not p.is_absolute() else p.resolve())
            spec['paths']=[resolve(p) for p in spec.get('paths',[])]
            if spec.get('database'):spec['database']=resolve(spec['database'])
        else:
            host=spec.get('host','')
            if not isinstance(host,str) or not re.fullmatch(r'[A-Za-z0-9_.@:\[\]-]{1,255}',host) or host.startswith('-'):
                raise ValueError('SSH-источнику нужен корректный host/алиас')
            if spec['machine']=='local':raise ValueError('SSH-источнику нужна отдельная метка machine')
            spec.setdefault('python','python' if spec.get('shell') in ('cmd','powershell') else 'python3')
            spec.setdefault('shell','posix')
            if spec['shell'] not in ('posix','cmd','powershell'):raise ValueError('Неизвестная оболочка SSH')
            spec.setdefault('timeout_seconds',45)
            if spec.get('virtualbox_vm') is not None and (not isinstance(spec['virtualbox_vm'],str) or not 1<=len(spec['virtualbox_vm'])<=160):
                raise ValueError('virtualbox_vm должен быть непустым именем или ID ВМ')
    return specs


def source_specs(config):
    return config.get('source_specs') or normalize_sources(config,Path(config.get('config_path','.')).resolve().parent)


def session_id(agent,raw,source=None):
    namespace=(source or {}).get('namespace','')
    return agent+':'+(namespace+':' if namespace else '')+str(raw)


def origin(path,source):
    return source.get('origin_map',{}).get(str(path),str(path))


def tag_file(con,file_id,source,path):
    values=(source['agent'],source['id'],source['machine'],origin(path,source))
    con.execute('UPDATE files SET agent=?,source_id=?,machine=?,origin_path=? WHERE id=? AND (agent<>? OR source_id<>? OR machine<>? OR origin_path<>?)',values+(file_id,)+values)


def register(con,spec,status='pending',error=''):
    from .ingest import now
    location=json.dumps(dict(paths=spec.get('paths',[]),database=spec.get('database'),host=spec.get('host'),inventory=spec.get('inventory',{})),ensure_ascii=False)
    with con:con.execute('INSERT INTO ingest_sources(id,agent,machine,transport,location,status,error,updated_at,enabled) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET agent=excluded.agent,machine=excluded.machine,transport=excluded.transport,location=excluded.location,status=excluded.status,error=excluded.error,updated_at=excluded.updated_at,enabled=excluded.enabled',
                        (spec['id'],spec['agent'],spec['machine'],spec['type'],location,status,error,now(),int(bool(spec['enabled']))))


def prepare_sources(con,config,stats,deadline=None,force=False,progress=None):
    prepared=[];host_failures={};vm_states={}
    from .availability import virtualbox_state
    from .transport import SSHUnavailableError
    configured=source_specs(config)
    with con:
        if configured:con.execute("UPDATE ingest_sources SET enabled=0,status='removed' WHERE id NOT IN ("+','.join('?' for _ in configured)+')',[s['id'] for s in configured])
        else:con.execute("UPDATE ingest_sources SET enabled=0,status='removed'")
    for spec in sorted(configured,key=lambda s:s['type']=='ssh'):
        if not spec['enabled']:
            register(con,spec,'disabled');continue
        try:
            if spec['type']=='ssh':
                host_key=(spec.get('ssh',''),spec['host'])
                reason=host_failures.get(host_key)
                vm=spec.get('virtualbox_vm')
                if not reason and vm:
                    vm_key=(spec.get('vboxmanage',''),vm)
                    if vm_key not in vm_states:
                        vm_states[vm_key]=virtualbox_state(spec)
                        if progress:progress(dict(machine=spec['machine'],vm=vm,status='vm_checked',vm_state=vm_states[vm_key] or 'unknown'))
                    vm_state=vm_states[vm_key]
                    if vm_state and vm_state!='running':
                        reason='ВМ '+vm+': '+vm_state
                        host_failures[host_key]=reason
                if reason:
                    register(con,spec,'skipped',reason)
                    stats['source_skips']=stats.get('source_skips',0)+1
                    if progress:progress(dict(source=spec['id'],agent=spec['agent'],machine=spec['machine'],status='skipped',reason=reason))
                    continue
                from .transport import sync_source
                register(con,spec,'syncing')
                if progress:progress(dict(source=spec['id'],agent=spec['agent'],machine=spec['machine'],status='syncing'))
                local=sync_source(spec,Path(config['database']).resolve().parent,deadline,force,progress)
            else:
                if progress:progress(dict(source=spec['id'],agent=spec['agent'],machine=spec['machine'],status='checking_local'))
                local=dict(spec);found=set()
                for value in local.get('paths',[]):
                    root=Path(value)
                    found.update(str(p.resolve()) for p in ([root] if root.is_file() else root.rglob('*.jsonl') if root.exists() else []))
                if local.get('database') and Path(local['database']).is_file():found.add(str(Path(local['database']).resolve()))
                local['inventory']=dict(files_found=len(found))
            available=any(Path(p).exists() for p in local.get('paths',[])) or (local.get('database') and Path(local['database']).exists())
            register(con,dict(spec,inventory=local.get('inventory',{})),local.get('sync_status','ok') if available else 'missing')
            if available:prepared.append(local)
            if progress:progress(dict(source=spec['id'],agent=spec['agent'],machine=spec['machine'],status='ready' if available else 'missing',inventory=local.get('inventory',{})))
        except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
            if isinstance(exc,SSHUnavailableError):host_failures[(spec.get('ssh',''),spec['host'])]=str(exc)
            register(con,spec,'error',type(exc).__name__+': '+str(exc)[:300])
            stats['source_errors']=stats.get('source_errors',0)+1
            if progress:progress(dict(source=spec['id'],agent=spec['agent'],machine=spec['machine'],status='unavailable',error=str(exc)))
    return prepared
