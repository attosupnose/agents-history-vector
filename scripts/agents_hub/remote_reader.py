"""Read-only SSH wire helper. Only configured JSONL and SQLite paths are exposed."""
import base64,gzip,hashlib,json,os,sqlite3,sys,tempfile,time
from pathlib import Path

def emit(value):
    sys.stdout.buffer.write(json.dumps(value,ensure_ascii=True).encode('ascii')+b'\n');sys.stdout.buffer.flush()

def digest_file(path,start,count):
    with path.open('rb') as f:f.seek(start);return hashlib.sha256(f.read(count)).hexdigest()

def run():
    config=json.loads(sys.stdin.buffer.readline())
    roots=[Path(p).expanduser().resolve() for p in config.get('paths',[])]
    database=Path(config['database']).expanduser().resolve() if config.get('database') else None
    def allowed(path):
        return (database is not None and path==database) or (path.suffix=='.jsonl' and any(path==r or r in path.parents for r in roots))
    emit(dict(ready=True,pid=os.getpid(),platform=os.name,protocol=1))
    for raw in sys.stdin.buffer:
        temp=None
        try:
            req=json.loads(raw);op=req.get('op')
            if op=='quit':break
            if op=='list':
                paths=set()
                for r in roots:
                    if r.is_file():paths.add(r)
                    elif r.is_dir():
                        for folder,dirs,files in os.walk(r,followlinks=False):
                            dirs[:]=[d for d in dirs if not (Path(folder)/d).is_symlink()]
                            paths.update(Path(folder)/name for name in files if name.endswith('.jsonl'))
                if database and database.is_file():paths.add(database)
                known=req.get('known',{})
                for p in sorted(paths,key=str):
                    if p.is_symlink() or not allowed(p.resolve()):continue
                    s=p.stat();old=known.get(str(p),{});size=s.st_size;offset=old.get('offset',0)
                    version=str(s.st_mtime_ns)+':'+str(size)
                    kind='sqlite' if p==database else 'jsonl'
                    if kind=='sqlite':
                        wal=Path(str(p)+'-wal');version+=':'+str(wal.stat().st_mtime_ns)+':'+str(wal.stat().st_size) if wal.exists() else ':no-wal'
                    append=bool(old and offset<=size and digest_file(p,0,old.get('head_len',0))==old.get('head_hash') and digest_file(p,max(0,offset-4096),min(offset,4096))==old.get('tail_hash')) if kind=='jsonl' else False
                    emit(dict(file=str(p),size=size,mtime_ns=s.st_mtime_ns,version=version,kind=kind,append_ok=append))
                emit(dict(done=True))
            elif op=='read':
                p=Path(req['path']).expanduser().resolve()
                if not allowed(p):raise ValueError('path_outside_configured_roots')
                deadline=time.monotonic()+float(req.get('seconds',40))
                if p==database:
                    fd,temp=tempfile.mkstemp(prefix='agent-logs-snapshot-',suffix='.sqlite');os.close(fd)
                    src=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=5);dst=sqlite3.connect(temp)
                    try:
                        src.execute('PRAGMA query_only=ON')
                        def progress(*args):
                            if time.monotonic()>deadline:raise TimeoutError('sqlite_snapshot_timeout')
                        src.backup(dst,pages=128,progress=progress,sleep=.01)
                    finally:src.close();dst.close()
                    p=Path(temp);offset=0;count=p.stat().st_size
                else:offset=max(0,int(req.get('offset',0)));count=max(0,int(req['count']))
                emit(dict(start=True,count=count))
                h=hashlib.sha256();written=0
                with p.open('rb') as f:
                    f.seek(offset)
                    while written<count:
                        if time.monotonic()>deadline:raise TimeoutError('read_timeout')
                        block=f.read(min(1024*1024,count-written))
                        if not block:break
                        h.update(block);written+=len(block)
                        emit(dict(data=base64.b64encode(gzip.compress(block,compresslevel=1)).decode('ascii')))
                emit(dict(done=True,bytes=written,sha256=h.hexdigest()))
            else:raise ValueError('unknown_operation')
        except (OSError,ValueError,sqlite3.Error,TimeoutError) as exc:emit(dict(error=type(exc).__name__))
        finally:
            if temp:
                try:os.unlink(temp)
                except OSError:pass

if __name__=='__main__':run()
