import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_config(path=None):
    path = Path(path or ROOT / "config.json").resolve()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    base = path.parent
    data["config_path"] = str(path)
    db = Path(data.get("database", "data/agent-logs.db")).expanduser()
    data["database"] = str((base / db).resolve() if not db.is_absolute() else db)
    data["sources"] = [str((base / p).resolve() if not p.is_absolute() else p)
                       for p in (Path(s).expanduser() for s in data.get("sources",[]))]
    data.setdefault("chunk_chars", 6000)
    data.setdefault("chunk_overlap", 200)
    data.setdefault("batch_lines", 100)
    data.setdefault("max_record_bytes", 64 * 1024 * 1024)
    data.setdefault("port", 8765)
    if data.get('zcode'):
        z=data['zcode']
        def resolve(value):
            p=Path(value).expanduser()
            return str((base/p).resolve() if not p.is_absolute() else p)
        z['database']=resolve(z['database'])
        z['rollout_sources']=[resolve(s) for s in z.get('rollout_sources',[])]
    if not 0 <= data["chunk_overlap"] < data["chunk_chars"]:
        raise ValueError("chunk_overlap must be smaller than chunk_chars")
    from .sources import normalize_sources
    data['source_specs']=normalize_sources(data,base)
    return data
