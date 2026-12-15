import sys
from pathlib import Path


class Tee:
    def __init__(self, stream, log):
        self.stream,self.log=stream,log
    def write(self,text):
        self.stream.write(text);self.log.write(text);self.log.flush()
        return len(text)
    def flush(self):
        self.stream.flush();self.log.flush()
    def isatty(self):
        return False
    def __getattr__(self,name):
        return getattr(self.stream,name)


def mirror_output(path):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    log=path.open('a',encoding='utf-8',buffering=1)
    sys.stdout=Tee(sys.stdout,log);sys.stderr=Tee(sys.stderr,log)
    return log
