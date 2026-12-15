"""Incremental SSH mirrors with OpenSSH aliases/auth and consistent DB snapshots."""
import base64,gzip,hashlib,json,os,queue,shlex,subprocess,threading,time
from pathlib import Path
TRANSFER_BYTES=32*1024*1024


class SSHUnavailableError(RuntimeError):
    """SSH host could not establish the initial reader connection."""


def remote_command(spec):
    program=Path(__file__).with_name('remote_reader.py').read_bytes()
    program=program[:program.index(b"if __name__")] + b'run()\n'
    loader="import base64;exec(base64.b64decode('"+base64.b64encode(program).decode()+"'))"
    args=[spec['python'],'-u','-c',loader]
    if spec['shell']=='posix':return ' '.join(shlex.quote(a) for a in args)
    if spec['shell']=='powershell':return '& '+' '.join("'"+a.replace("'","''")+"'" for a in args)
    # OpenSSH's default cmd /c differs from cmd /s /c when stripping quotes.
    # An explicit inner /s gives paths with spaces the same rules on both.
    return 'cmd.exe /d /s /c "'+subprocess.list2cmdline(args)+'"'


class RemoteReader:
    def __init__(self,spec,deadline):
        self.deadline=deadline;self.timeout=float(spec.get('timeout_seconds',45));self.output=queue.Queue(maxsize=16);self.errors=bytearray();self.stopped=threading.Event()
        args=[spec.get('ssh','ssh.exe' if os.name=='nt' else 'ssh'),'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=2',spec['host'],remote_command(spec)]
        self.process=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        def read():
            try:
                while True:
                    line=self.process.stdout.readline(2*1024*1024+1)
                    if not line:break
                    if len(line)>2*1024*1024:raise ValueError('SSH frame exceeds limit')
                    value=json.loads(line)
                    while not self.stopped.is_set():
                        try:self.output.put(value,timeout=.2);break
                        except queue.Full:pass
            except (ValueError,OSError) as exc:
                try:self.output.put_nowait(exc)
                except queue.Full:pass
            finally:
                try:self.output.put_nowait(None)
                except queue.Full:pass
        def errors():
            while chunk:=self.process.stderr.read(1024):
                if len(self.errors)<4096:self.errors.extend(chunk[:4096-len(self.errors)])
        self.reader=threading.Thread(target=read,daemon=True);self.stderr_reader=threading.Thread(target=errors,daemon=True)
        self.reader.start();self.stderr_reader.start()
        try:
            self.send(dict(paths=spec.get('paths',[]),database=spec.get('database')))
            hello=self.receive()
            if not hello.get('ready') or hello.get('protocol')!=1:raise RuntimeError('Неизвестный протокол SSH')
            self.remote_pid=hello.get('pid')
        except BaseException as exc:
            self.close()
            if isinstance(exc,TimeoutError) or (isinstance(exc,RuntimeError) and self.process.returncode==255):
                raise SSHUnavailableError('Нет SSH-соединения с '+spec['host']) from exc
            raise

    def send(self,value):
        self.process.stdin.write(json.dumps(value).encode()+b'\n');self.process.stdin.flush()

    def receive(self):
        remaining=min(self.timeout,max(0,self.deadline-time.monotonic()))
        try:value=self.output.get(timeout=remaining)
        except queue.Empty:raise TimeoutError('Лимит времени SSH-сбора') from None
        if isinstance(value,Exception):raise RuntimeError('Некорректный ответ SSH') from value
        if value is None:raise RuntimeError('SSH-соединение завершилось; проверь host, Python и авторизацию')
        if value.get('error')=='TimeoutError':raise TimeoutError('Лимит удаленного чтения')
        if value.get('error'):raise RuntimeError('Удаленный сборщик: '+value['error'])
        return value

    def close(self):
        p=self.process
        self.stopped.set()
        try:
            if p.stdin and not p.stdin.closed:
                try:p.stdin.close()
                except OSError:pass
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:p.wait(timeout=2)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=2)
        finally:
            for stream in (p.stdout,p.stderr):
                if stream:stream.close()
            self.reader.join(timeout=1);self.stderr_reader.join(timeout=1)


def checkpoint(path):
    size=path.stat().st_size;head_len=min(size,4096)
    with path.open('rb') as f:
        head=hashlib.sha256(f.read(head_len)).hexdigest();f.seek(max(0,size-4096));tail=hashlib.sha256(f.read(min(size,4096))).hexdigest()
    return dict(offset=size,head_len=head_len,head_hash=head,tail_hash=tail)


def sync_source(spec,data,deadline=None,force=False,progress=None):
    cache=data/'sources'/spec['id']
    if not cache.resolve().is_relative_to(data.resolve()):raise ValueError('Некорректный путь SSH-кеша')
    cache.mkdir(parents=True,exist_ok=True);state_path=cache/'sync-state.json'
    state=json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
    deadline=min(deadline or float('inf'),time.monotonic()+float(spec.get('max_sync_seconds',120)))
    def save():
        temp=state_path.with_suffix('.tmp');temp.write_text(json.dumps(state),encoding='utf-8');temp.replace(state_path)
    remote=None;status='ok';manifest=None
    try:
        if time.monotonic()>=deadline:raise TimeoutError('Лимит времени SSH-сбора')
        remote=RemoteReader(spec,deadline)
        remote.send(dict(op='list',known={} if force else state))
        manifest=[]
        while True:
            value=remote.receive()
            if value.get('done'):break
            if 'file' in value:manifest.append(value)
            if len(manifest)>100000:raise RuntimeError('Слишком много удаленных файлов')
        for info in manifest:
            original=info['file'];old=state.get(original,{})
            name=hashlib.sha256(original.encode()).hexdigest()+('.sqlite' if info['kind']=='sqlite' else '.jsonl')
            target=cache/name
            if not force and target.exists() and old.get('version')==info['version'] and (info['kind']=='sqlite' or old.get('offset')==info['size']):continue
            append=not force and info['kind']=='jsonl' and info['append_ok'] and target.exists()
            offset=target.stat().st_size if append else 0
            while True:
                if time.monotonic()>=deadline:raise TimeoutError('Лимит времени SSH-сбора')
                count=min(TRANSFER_BYTES,info['size']-offset) if info['kind']=='jsonl' else 0
                temp=target if append else target.with_suffix(target.suffix+'.part')
                remote.send(dict(op='read',path=original,offset=offset,count=count,seconds=max(1,min(40,deadline-time.monotonic()))))
                transfer(remote,temp,target,append,offset)
                os.utime(target,ns=(info['mtime_ns'],info['mtime_ns']))
                state[original]=dict(version=info['version'],kind=info['kind'],cache_name=name,**(checkpoint(target) if info['kind']=='jsonl' else {}));save()
                if progress:progress(dict(source=spec['id'],file=original,bytes_saved=target.stat().st_size,total_bytes=info['size']))
                offset=target.stat().st_size;append=True
                if info['kind']=='sqlite' or offset>=info['size']:break
    except TimeoutError:status='paused';save()
    finally:
        if remote:remote.close()
    local=dict(spec,paths=[],origin_map={},sync_status=status)
    local.pop('database',None)
    for original,item in state.items():
        path=cache/item['cache_name']
        if not path.resolve().is_relative_to(cache.resolve()):raise ValueError('Некорректный путь в SSH-кеше')
        if not path.exists():continue
        local['origin_map'][str(path)]='ssh://'+spec['host']+'/'+original.replace('\\','/')
        if item['kind']=='sqlite':local['database']=str(path)
        else:local['paths'].append(str(path))
    local['inventory']=dict(cached_files=len(local['paths'])+int('database' in local),files_found=len(manifest) if manifest is not None else None,bytes_total=sum(i['size'] for i in manifest) if manifest is not None else None)
    return local


def transfer(remote,temp,target,append,offset):
    start=remote.receive()
    if not start.get('start'):raise RuntimeError('Неизвестный ответ SSH read')
    expected=start['count'];received=0;digest=hashlib.sha256()
    try:
        with temp.open('ab' if append else 'wb') as f:
            while True:
                value=remote.receive()
                if value.get('done'):
                    if received!=expected or value.get('bytes')!=received or value.get('sha256')!=digest.hexdigest():raise RuntimeError('Неполная передача SSH')
                    break
                packed=base64.b64decode(value['data'],validate=True)
                # Frames are limited to 1 MiB before compression as well.
                import zlib
                inflater=zlib.decompressobj(16+zlib.MAX_WBITS)
                block=inflater.decompress(packed,1024*1024+1)
                if len(block)>1024*1024 or not inflater.eof:raise RuntimeError('Некорректный размер SSH-фрагмента')
                f.write(block);digest.update(block);received+=len(block)
        if not append:temp.replace(target)
    except BaseException:
        if append:
            with target.open('r+b') as f:f.truncate(offset)
        elif temp.exists():temp.unlink()
        raise
