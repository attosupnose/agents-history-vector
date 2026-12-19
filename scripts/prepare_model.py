"""Download the public local embedding model; never sends history text."""
import pathlib,sys,time,json
ROOT=pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8')
from scripts.agents_hub.progress import mirror_output
mirror_output(ROOT/'data/model-setup.log')
print('Загрузка локальной модели для русского и английского поиска…',flush=True)
from fastembed import TextEmbedding
started=time.monotonic()
model=TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2',
                    cache_dir=str(ROOT/'data/models'),threads=2)
vectors=list(model.embed(['Обсуждение поиска по истории.','Поиск похожих прошлых разговоров.']))
print(json.dumps({'ready':True,'dimensions':len(vectors[0]),'seconds':round(time.monotonic()-started,1)},ensure_ascii=False),flush=True)
print('Модель сохранена локально. Содержимое логов никуда не отправлялось.',flush=True)
