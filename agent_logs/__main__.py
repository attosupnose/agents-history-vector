import argparse
import json
import sqlite3
import sys

from .config import load_config
from .db import backup, connect, initialize
from .ingest import index_lock, ingest
from .scheduler import schedule
from .monitor import monitor
from .search import context, final_answer, read_message, search, session_page, status
from .web import serve


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2), flush=True)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Локальная история агентов: импорт, поиск и интерфейс")
    parser.add_argument("--config", help="Путь к config.json")
    parser.add_argument('--log-file',help='Дублировать вывод в UTF-8 файл')
    sub = parser.add_subparsers(dest="command", required=True)
    index = sub.add_parser("index", help="Обновить индекс новых логов")
    index.add_argument("--max-seconds", type=int, default=0, help="Остановиться с сохранением прогресса; 0 — без ограничения")
    index.add_argument("--force", action="store_true", help="Повторно импортировать все исходные файлы")
    vec=sub.add_parser('vectors',help='Обновить локальный векторный индекс')
    vec.add_argument('--max-seconds',type=int,default=240)
    refresh=sub.add_parser('refresh',help='Обновить историю, затем векторы в общем лимите времени')
    refresh.add_argument('--max-seconds',type=int,default=240)
    refresh.add_argument('--scheduled-log',help='Краткий журнал задачи, последние 10 строк')
    refresh.add_argument('--text',action='store_true',help='Понятный текстовый отчёт вместо JSON')
    find = sub.add_parser("search", help="Искать по тексту")
    find.add_argument("query")
    find.add_argument("--mode", choices=["words", "substring",'semantic','hybrid'], default="words")
    find.add_argument('--group-threads',action='store_true')
    find.add_argument('--agent',action='append',dest='engines',help='Источник: codex, zcode, claude, opencode')
    find.add_argument("--project", action='append', dest='projects')
    find.add_argument('--exclude-project',action='append',dest='exclude_projects')
    find.add_argument('--types',nargs='+',choices=['user','assistant','reasoning','tool','final','turn_end'])
    find.add_argument('--sort',choices=['relevance','date_desc','date_asc'],default='relevance')
    find.add_argument('--include-internal',action='store_true',help='Включить технические сессии автоматической проверки разрешений')
    find.add_argument('--include-subagents',action='store_true',help='Включить дочерние сессии агентов')
    find.add_argument('--session',default='',help='Ограничить поиск сессией: ID или имя JSONL-файла')
    find.add_argument("--since", default="")
    find.add_argument("--until", default="")
    find.add_argument("--role", choices=["user", "assistant", "tool"], default="")
    find.add_argument("--limit", type=int, default=20)
    find.add_argument("--offset", type=int, default=0)
    investigation = sub.add_parser("investigate", help="Найти историю вопроса с контекстом и концом сессии")
    investigation.add_argument("query")
    investigation.add_argument("--limit", type=int, default=5)
    investigation.add_argument("--since", default="")
    investigation.add_argument("--until", default="")
    investigation.add_argument("--agent", action="append", dest="engines")
    investigation.add_argument("--machine", action="append", dest="machines")
    investigation.add_argument("--project", action="append", dest="projects")
    ui = sub.add_parser("serve", help="Открыть локальный веб-сервер (Ctrl+C для остановки)")
    ui.add_argument("--port", type=int)
    sub.add_parser("status", help="Статистика базы и последнего импорта")
    sub.add_parser("health", help="Краткая проверка свежести индекса")
    sub.add_parser('statistics',help='Счетчики всей истории по каждому агенту и типу')
    watch=sub.add_parser('monitor',help='Показывать прогресс импорта в консоли')
    watch.add_argument('--log',help='Дублировать вывод в UTF-8 файл')
    watch.add_argument('--seconds',type=int,default=1800)
    watch.add_argument('--interval',type=int,default=5)
    msg = sub.add_parser("message", help="Прочитать сообщение из базы")
    msg.add_argument("id", type=int)
    msg.add_argument("--start", type=int, default=0)
    ctx = sub.add_parser("context", help="Прочитать соседние сообщения")
    ctx.add_argument("id", type=int)
    ctx.add_argument('--types',nargs='+',choices=['user','assistant','reasoning','tool','final','turn_end'])
    final=sub.add_parser('final',help='Найти финальный ответ для сообщения')
    final.add_argument('id',type=int)
    ses = sub.add_parser("session", help="Прочитать страницу сессии")
    ses.add_argument("id")
    ses.add_argument("--page", type=int, default=0)
    ses.add_argument('--include-subagents',action='store_true')
    task = sub.add_parser("schedule", help="Управление задачей Планировщика Windows")
    task.add_argument("operation", choices=["install", "status", "run", "remove"])
    save = sub.add_parser("backup", help="Создать согласованную резервную копию базы")
    save.add_argument("target")
    sub.add_parser("check", help="Проверить целостность базы и обоих FTS-индексов")
    args = parser.parse_args()
    if args.log_file:
        from .progress import mirror_output
        mirror_output(args.log_file)
    config = load_config(args.config)
    try:
        if args.command == "index":
            if args.max_seconds < 0:
                raise ValueError("max-seconds должен быть неотрицательным")
            emit(ingest(config, max_seconds=args.max_seconds, force=args.force, progress=emit))
        elif args.command=='refresh':
            from .refresh import refresh as run_refresh
            from .text_report import RefreshReporter
            reporter=RefreshReporter() if args.text and not args.scheduled_log else None
            result=run_refresh(config,args.max_seconds,None if args.scheduled_log else reporter or emit,args.scheduled_log)
            if reporter:reporter.finish(result)
            elif not args.scheduled_log:emit(result)
        elif args.command=='vectors':
            if args.max_seconds<0:raise ValueError('max-seconds должен быть неотрицательным')
            from .vectors import index_vectors
            emit(index_vectors(config,args.max_seconds,emit))
        elif args.command == "schedule":
            emit(schedule(config, args.operation))
        elif args.command == "backup":
            backup(config["database"], args.target)
            emit({"backup": args.target})
        elif args.command == "check":
            with index_lock(config['database']) as acquired:
                if not acquired:
                    print('Индексатор работает; проверку целостности повторить после его завершения.',file=sys.stderr)
                    return 2
                con = connect(config["database"])
                try:
                    integrity = con.execute("PRAGMA quick_check").fetchone()[0]
                    foreign = [tuple(r) for r in con.execute("PRAGMA foreign_key_check")]
                    with con:
                        con.execute("INSERT INTO chunks_fts(chunks_fts,rank) VALUES('integrity-check',1)")
                        con.execute("INSERT INTO chunks_substring(chunks_substring,rank) VALUES('integrity-check',1)")
                    emit({"quick_check": integrity, "foreign_key_errors": foreign, "fts": "ok"})
                    return 0 if integrity == "ok" and not foreign else 1
                finally:
                    con.close()
        elif args.command == "serve":
            initialize(config["database"])
            from .vectors import configure_runtime
            configure_runtime(config)
            serve(config["database"], args.port or config["port"], config=config)
        elif args.command == "search":
            emit(search(config["database"], args.query, args.mode, '', args.since, args.until,
                        args.role, args.limit, args.offset, args.projects, args.exclude_projects,args.types,args.sort,args.include_internal,group_threads=args.group_threads,engines=args.engines,include_subagents=args.include_subagents,session_id=args.session))
        elif args.command == "investigate":
            from .agent_tools import investigate
            emit(investigate(config["database"], args.query, args.limit, args.since, args.until,
                             engines=args.engines, machines=args.machines, projects=args.projects))
        elif args.command == "health":
            from .agent_tools import index_health
            emit(index_health(config["database"]))
        elif args.command == "status":
            emit(status(config["database"]))
        elif args.command=='statistics':
            from .statistics import statistics
            emit(statistics(config['database']))
        elif args.command == "monitor":
            monitor(config['database'],args.log,args.seconds,args.interval)
        elif args.command == "message":
            emit(read_message(config["database"], args.id, args.start))
        elif args.command == "context":
            emit(context(config["database"], args.id,categories=args.types))
        elif args.command == 'final':
            emit(final_answer(config['database'],args.id))
        elif args.command == "session":
            emit(session_page(config["database"], args.id, args.page,include_subagents=args.include_subagents))
        return 0
    except (OSError, ValueError, RuntimeError, LookupError, sqlite3.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Остановлено. Подтверждённые пачки сохранены.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
