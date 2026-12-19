import json
import sqlite3
import logging
from logging.handlers import RotatingFileHandler
import uuid
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .search import context, final_answer, read_message, search, session_page, status
from .agent_tools import index_health, investigate
from .statistics import statistics
from .requests import search_requests, SearchCancelled
from .favorites import favorites,set_favorite
from . import __version__

STATIC = Path(__file__).parent / "static"


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, database, **kwargs):
        self.database = database
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        # Query strings may contain private fragments; do not write them to access logs.
        pass

    def send(self, code, data, mime="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def local_request(self):
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host not in allowed or (origin and origin not in {"http://" + h for h in allowed}):
            self.send(403, {"error": "Доступ разрешён только с локального адреса приложения"})
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send(403, {"error": "Внешние запросы запрещены"})
            return False
        return True

    def do_POST(self):
        try:
            size=int(self.headers.get('Content-Length','0'))
            if size<1 or size>16384:raise ValueError('Некорректный размер запроса')
            self.connection.settimeout(5)
            body=self.rfile.read(size)
        except (ValueError,TimeoutError):
            self.send(400,{'error':'Некорректный размер или неполное тело запроса'});return
        if not self.local_request():return
        path = urlsplit(self.path).path
        if path not in ('/api/favorites','/api/sync','/api/project/open','/api/schedule'):
            self.send(404,{'error':'Страница не найдена'});return
        try:
            if self.headers.get_content_type()!='application/json':raise ValueError('Ожидается application/json')
            payload=json.loads(body)
            if not isinstance(payload,dict):raise ValueError('Ожидается объект JSON')
            if path == '/api/schedule':
                from .schedule_settings import settings
                self.send(200, settings(getattr(self.server, 'config', None), payload))
                return
            if path == '/api/project/open':
                if payload:raise ValueError('Папка проекта фиксирована; параметры не принимаются')
                from .local_project import open_project_folder
                self.send(200,open_project_folder());return
            if path == '/api/sync':
                controller = getattr(self.server,'sync_controller',None)
                if controller is None:
                    self.send(503,{'error':'Синхронизация недоступна без конфигурации сервера'});return
                started,run_id = controller.start()
                self.send(202 if started else 409,{'started':started,'id':run_id,
                          'error':None if started else 'Синхронизация уже выполняется'});return
            self.send(200,set_favorite(self.database,payload.get('session_id',''),payload.get('favorite'),payload.get('title')))
        except (ValueError,TypeError) as exc:self.send(400,{'error':str(exc)})
        except LookupError as exc:self.send(404,{'error':str(exc)})
        except sqlite3.OperationalError:self.send(503,{'error':'База занята. Повтори запрос.'})
        except RuntimeError as exc:self.send(503,{'error':str(exc)})
        except ConnectionError:pass
        except Exception:
            logging.exception('POST request failed: %s',path)
            self.send(500,{'error':'Не удалось выполнить запрос; подробности в журнале сервера.'})

    def do_GET(self):
        if not self.local_request():return
        parsed = urlsplit(self.path)
        params = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        routes = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  '/quick-filters.js': ('quick-filters.js','text/javascript; charset=utf-8'),
                  '/statistics.js': ('statistics.js','text/javascript; charset=utf-8'),
                  '/usage-statistics.js': ('usage-statistics.js','text/javascript; charset=utf-8'),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        routes['/paging.css']=('paging.css','text/css; charset=utf-8')
        routes['/session-actions.js']=('session-actions.js','text/javascript; charset=utf-8')
        routes['/session-actions.css']=('session-actions.css','text/css; charset=utf-8')
        for name in ('language.js','schedule.js'):
            routes['/'+name]=(name,'text/javascript; charset=utf-8')
        routes['/sync.js']=('sync.js','text/javascript; charset=utf-8')
        routes['/sync.css']=('sync.css','text/css; charset=utf-8')
        routes['/favicon.svg']=('favicon.svg','image/svg+xml')
        routes['/project-link.js']=('project-link.js','text/javascript; charset=utf-8')
        routes['/project-link.css']=('project-link.css','text/css; charset=utf-8')
        try:
            lists={}
            for key in ('projects','exclude_projects','categories','authors','types','engines','machines','exclude_sessions'):
                value=json.loads(params[key]) if key in params else None
                if value is not None and (not isinstance(value,list) or any(not isinstance(v,str) for v in value)):
                    raise ValueError('Некорректный список фильтров')
                lists[key]=value
            if parsed.path in routes:
                file, mime = routes[parsed.path]
                self.send(200, (STATIC / file).read_bytes(), mime)
            elif parsed.path == '/api/schedule':
                from .schedule_settings import settings
                self.send(200, settings(getattr(self.server, 'config', None)))
            elif parsed.path == "/api/status":
                self.send(200, dict(status(self.database),version=__version__))
            elif parsed.path == "/api/health":
                self.send(200, index_health(self.database))
            elif parsed.path == '/api/version':
                self.send(200,{'version':__version__})
            elif parsed.path == '/api/project':
                from .local_project import project_info
                self.send(200,project_info())
            elif parsed.path == '/api/sync':
                from .sync_runs import SyncRuns
                store=SyncRuns(self.database)
                self.send(200,store.detail(params['id']) if params.get('id') else store.recent(params.get('page',0),params.get('page_size',8)))
            elif parsed.path == '/api/help':
                from .api_docs import documentation
                self.send(200,documentation(self.server.server_address[1]))
            elif parsed.path == '/api/favorites':
                self.send(200,favorites(self.database))
            elif parsed.path == '/api/statistics':
                self.send(200,statistics(self.database))
            elif parsed.path == '/api/search/cancel':
                key=params.get('request_id','')
                uuid.UUID(key)
                search_requests.cancel(key)
                self.send(200, {'cancelled':True})
            elif parsed.path == "/api/search":
                key=params.get('request_id') or str(uuid.uuid4())
                uuid.UUID(key)
                control=search_requests.start(key)
                try:
                    result=search(self.database, params.get("q", ""), params.get("mode", "words"),
                                      params.get("project", ""), params.get("since", ""), params.get("until", ""),
                                      params.get("role", ""), params.get("limit", 10), params.get("offset", 0), sort=params.get('sort','date_desc'),include_internal=params.get('include_internal')=='1',
                                      group_threads=params.get('group_threads')=='1',collapsed_threads=json.loads(params.get('collapsed_threads','{}')),
                                      control=control,count_total=False,include_subagents=params.get('include_subagents')=='1',session_id=params.get('session_id',''),last_page=params.get('last')=='1',**{k:lists[k] for k in ('projects','exclude_projects','categories','engines','machines','authors','exclude_sessions')})
                    control.check()
                    self.send(200, result)
                finally:
                    search_requests.finish(key)
            elif parsed.path == "/api/investigate":
                self.send(200, investigate(
                    self.database, params.get('q', ''), params.get('limit', 5),
                    params.get('since', ''), params.get('until', ''),
                    engines=lists['engines'], machines=lists['machines'],
                    projects=lists['projects']))
            elif parsed.path == "/api/context":
                self.send(200, context(self.database, params.get("id", ""), params.get("radius", 5), lists['categories'],lists['authors'],lists['types']))
            elif parsed.path == "/api/final":
                self.send(200,final_answer(self.database,params.get('id','')))
            elif parsed.path == "/api/message":
                self.send(200, read_message(self.database, params.get("id", ""), params.get("start", 0),params.get('limit',20000)))
            elif parsed.path == "/api/session":
                self.send(200, session_page(self.database, params.get("id", ""), params.get("page", 0), categories=lists['categories'],authors=lists['authors'],types=lists['types'],anchor=params.get('anchor'),include_subagents=params.get('include_subagents')=='1',viewport_height=params.get('viewport_height'),viewport_width=params.get('viewport_width')))
            else:
                self.send(404, {"error": "Страница не найдена"})
        except (ValueError, TypeError) as exc:
            self.send(400, {"error": str(exc)})
        except LookupError as exc:
            self.send(404, {"error": str(exc)})
        except sqlite3.OperationalError:
            self.send(503, {"error": "Запрос занял слишком много времени или база занята. Уточни запрос и повтори."})
        except SearchCancelled as exc:
            self.send(409, {"error": str(exc)})
        except (RuntimeError, TimeoutError) as exc:
            self.send(503, {"error": str(exc)})
        except ConnectionError:
            pass
        except Exception:
            logging.exception('Request failed: %s', parsed.path)
            self.send(500, {'error':'Внутренняя ошибка сервера. Повтори запрос; подробности записаны в журнал сервера.'})


def serve(database, port=8765, config=None):
    logging.getLogger(__name__).setLevel(logging.INFO)
    handler=RotatingFileHandler(Path(database).resolve().parent/'server.log',maxBytes=65536,backupCount=1,encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.getLogger().addHandler(handler)
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, database=database))
    server.daemon_threads = True
    if config:
        from .sync_runs import SyncController
        server.config = config
        server.sync_controller = SyncController(config)
    def warm_model():
        con=None
        try:
            from .db import connect
            con=connect(database,readonly=True)
            exists=con.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_profile'").fetchone()
            ready=exists and con.execute("SELECT 1 FROM semantic_profile WHERE key='profile'").fetchone()
            con.close();con=None
            if ready:
                from .vectors import model_for
                started=time.monotonic()
                model_for(database)
                logging.getLogger(__name__).info('Search model ready in %.2f seconds',time.monotonic()-started)
        except Exception:
            logging.exception('Search model warmup failed')
        finally:
            if con:con.close()
    threading.Thread(target=warm_model,name='search-model-warmup',daemon=True).start()
    print(f"Интерфейс: http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        logging.getLogger().removeHandler(handler)
        handler.close()
