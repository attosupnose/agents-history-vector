# API + MCP · Agents History Vector

[English](API-MCP.md) · [Русский](API-MCP.ru.md)

Команды выполняются из корня проекта. [Настройка источников](SOURCES.ru.md) · [Резервная копия и перенос](OPERATIONS.ru.md)

HTTP API работает в том же процессе, что и интерфейс. Базовый адрес:
**`http://127.0.0.1:8765`**. Ответы — JSON в UTF-8; ключ API для локального доступа
не требуется. Это руководство описывает подключение и методы текущей версии.

## Подключение

### На этом ПК

Если интерфейс открывается, сервер уже работает. Проверка из PowerShell:

```powershell
$base = 'http://127.0.0.1:8765'
Invoke-RestMethod "$base/api/version"
Invoke-RestMethod "$base/api/help"
```

Если соединения нет, запусти сервер в отдельной консоли:

```powershell
# Из корня проекта
.\.venv\Scripts\python.exe -m scripts serve
```

Сервер работает до Ctrl+C. Новая установка и CPU-окружение описаны в [README](../README.ru.md).
Для фонового запуска в Windows используй `.\scripts\start.ps1 -NoBrowser`.

MCP `agentsMemory` и CLI читают SQLite напрямую и работают даже при выключенном
веб-сервере; HTTP API в этом случае недоступен. Импорт имеет отдельное расписание.
Если порт изменён через `serve --port`, замени его в `$base` и URL.
Агенту нужен HTTP-клиент: PowerShell, Python `urllib` или `curl`; отдельный SDK не нужен.

### С другого ПК

На ПК с базой должны работать приложение и SSH-сервер. На клиентском ПК открой туннель:

```powershell
ssh -N -L 8765:127.0.0.1:8765 user@ПК_С_БАЗОЙ
```

Пока эта консоль открыта, клиент использует тот же адрес `http://127.0.0.1:8765`.
Порт клиента должен быть свободен. Здесь порт одинаков с обеих сторон, потому что
приложение проверяет Host/Origin относительно своего порта. Сервер слушает loopback;
публиковать порт приложения в сеть для такого подключения не требуется.

### Инструкция для агента

Можно добавить в его рабочую инструкцию:

```text
История диалогов: HTTP API http://127.0.0.1:8765. Прочитай GET /api/help.
Для вопроса о прежнем решении начни с GET /api/investigate?q=... и проверь GET /api/health.
Для точного поиска используй GET /api/search с limit=10 и фильтрами.
Для точных команд выбирай words/substring, для близких формулировок — hybrid.
Из результата бери id и session_id; сообщение, контекст и сессию читай отдельными запросами.
Длинный текст дочитывай по has_more/next_start, результаты — по has_more/offset.
В ответе указывай session_id, timestamp и source_ref/path найденной записи.
```

### Проверка свежести и поиск истории решения

`GET /api/health` быстро возвращает версию, последний запуск импорта, его возраст
в секундах, состояния источников и число ошибок чтения. Этот метод не сканирует
все сообщения и не возвращает список проектов. Если недавней беседы нет в выдаче,
сначала посмотри `last_run.finished_at`: сообщения после него могли ещё не попасть
в индекс.

`GET /api/investigate?q=перетаскивание%20окон&limit=5` ищет точную фразу и слова
сначала в сообщениях пользователя, затем в ответах агента. Он возвращает по одному
результату на сессию: найденное сообщение с источником, соседний текст, последние
сообщения пользователя и финальные ответы этой сессии. `session_tail` может
касаться уже другой темы; проверяй хронологию и подтверждение пользователя, прежде
чем утверждать, что исправление помогло.

Параметры: `q` обязателен; `limit` от 1 до 10 (по умолчанию 5); `since`/`until`
задают даты ISO; `engines`, `machines`, `projects` — JSON-массивы как в `/api/search`.
Обычный `/api/search` остаётся для точных фрагментов кода, фильтров и постраничной
выдачи. Для чтения сообщения целиком используй `/api/message`, для соседей —
`/api/context`.

## Синхронизация

`GET /api/schedule` возвращает поддержку планировщика (`supported`), состояние задания
(`installed`), часы начала и окончания и часовой пояс. На системах без поддержки
возвращается только `{"supported":false}`.

`POST /api/schedule` с JSON `{"operation":"install","start_hour":3,"end_hour":7,"timezone":"UTC"}`
обновляет `schedule_window` в конфигурации и регистрирует ежедневное задание Windows.
Часы целые, от 0 до 23, начало раньше окончания. Значение `local` использует часы сервера.
Для удаления задания отправьте `{"operation":"remove"}`. Настройки окна сохранятся.

`GET /api/sync` возвращает `runs` (текущая страница запусков), `active` (ID текущего запуска
или `null`), `total`, `page`, `page_size`, `page_count` и `scheduled_log` (старый краткий журнал расписания).
Параметры: `page` — номер от 0, `page_size` — 1–50, по умолчанию 8. Страницы включают старые записи импорта из основной SQLite-базы, без изменений исходных данных.
У запуска есть `id`, `source` (`ui`, `cli`, `scheduled`, `archive`), `started_at`, `finished_at`,
`status` и `result` с итогом импорта, векторов и длительностями. Старые записи расписания
помечены `legacy:true`: у них сохранился только краткий итог. Архив импорта имеет также `legacy_kind:"import"`; результат векторизации для таких запусков неизвестен.

`GET /api/sync?id=<UUID>` возвращает запуск и поле `log` — последние 128 КиБ его
отдельного лога. Логи новых запусков хранятся в `data/sync-logs/<UUID>.log`, история —
в `data/agent-logs.sync.db`, отдельно от переписок и журнала веб-сервера.

`POST /api/sync` с `Content-Type: application/json` и телом `{}` запускает импорт
и векторизацию в фоне с общим лимитом 240 секунд, включая дневное время.
Ответ `202`: `{"started":true,"id":"<UUID>","error":null}`. Если синк уже работает,
ответ `409`, `started:false`, `id` текущего запуска. Блокировка общая для UI, CLI
и расписания. GET-запросы синк не запускают. Все методы проверяют локальные Host/Origin.

## Быстрый поиск

Локальная папка сайта: `GET /api/project` возвращает `path` и `uri`.
`POST /api/project/open` с JSON `{}` открывает фиксированную папку проекта
в Проводнике на ПК с сервером; путь или другие параметры не принимаются.
Оба метода ограничены локальным адресом приложения, POST проверяет Origin.

Готовый URL с запросом и фильтрами возвращает JSON:

```text
http://127.0.0.1:8765/api/search?q=mono&mode=words&since=2026-10-01&sort=date_desc&limit=10
```

Каждый API-запрос задаёт собственные фильтры. Настройки текущего поиска в браузере
к нему автоматически не добавляются.

### PowerShell

Функция кодирует кириллицу, пробелы, пути и JSON в query string:

```powershell
$base = 'http://127.0.0.1:8765'
function Get-LogsApi {
    param([string]$Path, [System.Collections.IDictionary]$Params = @{})
    $query = ($Params.GetEnumerator() | ForEach-Object {
        [uri]::EscapeDataString([string]$_.Key) + '=' +
        [uri]::EscapeDataString([string]$_.Value)
    }) -join '&'
    Invoke-RestMethod -Uri ($base + $Path + '?' + $query) -TimeoutSec 60
}

$filters = [ordered]@{
    q = 'сервис mono'
    mode = 'hybrid'
    engines = ConvertTo-Json -Compress -InputObject @('claude')
    authors = ConvertTo-Json -Compress -InputObject @('user', 'agent')
    categories = ConvertTo-Json -Compress -InputObject @('user', 'assistant')
    since = '2026-09-30T21:00:00.000Z'
    until = '2026-10-15T21:00:00.000Z'
    sort = 'date_desc'
    limit = 10
    offset = 0
}
$result = Get-LogsApi '/api/search' $filters
$result.results | Select-Object id, session_id, timestamp, project, snippet
```

### Python, без дополнительных пакетов

```python
import json
from urllib.parse import urlencode
from urllib.request import urlopen

BASE = "http://127.0.0.1:8765"

def get(path, **params):
    params = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
              for k, v in params.items()}
    with urlopen(BASE + path + "?" + urlencode(params), timeout=60) as response:
        return json.load(response)

result = get("/api/search", q="сервис mono", mode="words", engines=["claude"],
             categories=["user", "assistant"], sort="date_desc", limit=10)
for message in result["results"]:
    print(message["id"], message["session_id"], message["snippet"])
```

Для `curl`:

```powershell
curl.exe --get 'http://127.0.0.1:8765/api/search' --data-urlencode 'q=mono' --data-urlencode 'mode=words' --data-urlencode 'limit=10'
```

## Поиск: `GET /api/search`

| Параметр | Значение и поведение |
|---|---|
| `q` | Текст до 1000 символов. Без текста и `session_id` — последние запросы пользователя, по одному на сессию; с `session_id` — просмотр сообщений этой сессии |
| `mode` | `words` по умолчанию; `substring`, `semantic`, `hybrid` |
| `sort` | `date_desc` по умолчанию; `date_asc`, `relevance` |
| `since` | Нижняя граница времени включительно, ISO 8601 |
| `until` | Верхняя граница времени исключительно, ISO 8601 |
| `projects` | JSON-массив полных путей проектов для включения |
| `exclude_projects` | JSON-массив полных путей проектов для исключения |
| `engines` | JSON-массив: `codex`, `claude`, `zcode` |
| `machines` | JSON-массив: `local`, `archive`, `remote` или ID из `/api/status` |
| `authors` | JSON-массив: `user`, `agent`; в поиске `agent` объединяет роли assistant/tool |
| `categories` | JSON-массив: `user`, `assistant`, `reasoning`, `tool`, `turn_end`; старый `final` также принимается |
| `session_id` | Полный ID, исходный ID или имя JSONL; при неоднозначности нужен полный ID |
| `exclude_sessions` | JSON-массив полных ID, до 200; исключает также потомков |
| `include_subagents` | `0` по умолчанию; `1` включает субагентов, при `session_id` добавляет его потомков |
| `include_internal` | `0` по умолчанию; `1` включает служебные сессии. Признак субагента учитывается независимо |
| `group_threads` | `0` по умолчанию; `1` оставляет один результат из каждой сессии по текущей сортировке |
| `collapsed_threads` | JSON-объект `{"provider:ID":123}`: оставить в этой сессии только сообщение 123 |
| `limit` | Размер страницы: 1–100, по умолчанию 10 |
| `offset` | Смещение с нуля, максимум 1 000 000 |
| `last` | `1` — полный подсчёт и последняя страница |
| `request_id` | Необязательный UUID для отмены; новый для каждого запроса |
| `project`, `role` | Старые одиночные фильтры: точный путь проекта; роль `user`, `assistant` или `tool` |

Все фильтры пересекаются. Например, автор `user` и категория `tool` дадут пустую выдачу.
`projects` и `exclude_projects` принимают до 200 точных путей из ответов или `/api/status`.
Проект сообщения — рабочая папка этой записи; папка запуска сессии хранится отдельно.

Массивы и объекты сериализуются в JSON и кодируются в URL:
`engines=["claude"]` → `engines=%5B%22claude%22%5D`.
Отсутствующий фильтр или JSON `null` не ограничивает выборку.
Пустые `engines`, `machines`, `authors`, `categories` дают ноль результатов;
пустые списки проектов и исключений не добавляют ограничений.

Указывай часовой пояс явно. Дата `2026-10-01` без времени — полночь **UTC**.
Период 1–15 октября включительно по Москве:
`since=2026-09-30T21:00:00.000Z`, `until=2026-10-15T21:00:00.000Z`.

- `words`: все слова обязательны, каждое ищется как начало слова; порядок произвольный.
- `substring`: буквальная подстрока, подходит для точных путей и фрагментов кода.
- `semantic`: локальные векторы, близкие формулировки в готовой части индекса.
- `hybrid`: объединяет смысловую и текстовую выдачи.

В semantic/hybrid сортировка по дате действует на ближайших кандидатов, а не на все
сообщения базы. Сходство не является вероятностью. Текстовый поиск доступен для
всей импортированной истории независимо от покрытия векторов.

## Ответ и страницы результатов

Пример формы ответа текстового поиска; значения условные:

```json
{
  "results": [{
    "id": 123,
    "session_id": "claude:UUID",
    "agent": "claude",
    "machine": "remote",
    "project": "D:\\repo\\sample-app",
    "timestamp": "2026-10-11T19:31:07.197+00:00",
    "role": "assistant",
    "kind": "text",
    "channel": "final",
    "snippet": "Найденный фрагмент...",
    "path": "ssh://.../UUID.jsonl",
    "line_no": 3555,
    "source_ref": "Claude JSONL · строка 3555"
  }],
  "offset": 0,
  "has_more": true,
  "total": 11,
  "total_exact": false,
  "page_count": 2,
  "elapsed_ms": 140
}
```

Результат содержит фрагмент; полную запись читай через `/api/message`.
Маркеры `\ue000`/`\ue001` в snippet выделяют найденные слова, их можно удалить.
В смысловой выдаче может быть `distance`, в гибридной `fusion_score`.

`total_exact=false`: `total` — нижняя граница, `page_count` может расти.
В semantic/hybrid число относится к выбранным кандидатам (`candidate_total=true`),
`total_exact` может отсутствовать. Для непустого запроса без слов возможен короткий ответ с `results` и `has_more`.
Пустой глобальный запрос возвращает `recent_requests:true`: последнее подходящее сообщение пользователя каждой сессии. Фильтры применяются до выбора сообщения; группировка действует независимо от `group_threads`. В этом режиме `total` и `page_count` точные (`total_exact:true`), включая запросы UI.

Следующая страница с теми же фильтрами:

```powershell
if ($result.has_more) {
    $filters['offset'] = [int]$result.offset + [int]$filters.limit
    $result = Get-LogsApi '/api/search' $filters
}
```

`last=1` возвращает последнюю страницу; полный подсчёт может занять больше времени.
При обновлении базы между запросами состав страниц может измениться.
После принудительного переимпорта ID сообщения может измениться: для ссылки сохраняй
также session ID, время и источник.

## Сообщение, контекст, сессия и Final

### `GET /api/message`

`id` — обязательный числовой ID из поиска. `start` — смещение в символах Unicode,
по умолчанию 0; `limit` — 1–50 000, по умолчанию 20 000.
Ответ: метаданные, `text`, `text_length`, `start`, `next_start`, `has_more`.

Дочитать длинное сообщение, используя Python-функцию `get` выше:

```python
message_id = result["results"][0]["id"]
parts, start = [], 0
while True:
    chunk = get("/api/message", id=message_id, start=start, limit=20000)
    parts.append(chunk["text"])
    if not chunk["has_more"]:
        break
    start = chunk["next_start"]
text = "".join(parts)
```

### `GET /api/context`

Параметры: `id`, `radius` (1–30, по умолчанию 5), `authors`, `types`.
Возвращает до radius соседей с каждой стороны в той же сессии/файле, выбранную
запись, если она проходит фильтры, и `selected_id`. Текст записи — до 4000 символов;
остаток доступен через `/api/message`.

### `GET /api/session`

Параметры: `id` сессии, `page` с нуля, `anchor` (ID сообщения), `authors`, `types`,
`include_subagents=0/1`. Полный ID имеет вид `claude:UUID`, `codex:UUID`, `zcode:ID`
и может включать namespace; используй точное значение из поиска.

```powershell
$session = Get-LogsApi '/api/session' @{
    id = '00000000-0000-4000-8000-000000000001.jsonl'
    page = 0
    types = ConvertTo-Json -Compress -InputObject @('text')
}
$session.messages
```

Обычная HTTP-страница содержит до **30 сообщений**, текст каждого — до 4000 символов.
Параметр `limit` в URL этого метода сейчас не используется.
Ответ: `messages`, `session_id`, `page`, `page_count`, `total`, `has_more`,
`selected_id`, `final_message_id`, `session`. Следующая страница — `page + 1`,
последняя — `page=-1`. `anchor` открывает страницу с целевой записью и может добавить
её вопреки выбранным фильтрам, не меняя сами фильтры.

В `session`: `launch_project` — первая известная папка запуска, `project` — сохранённая
папка сессии, `title` — личное название из избранного. При включении субагентов
добавляются записи потомков в хронологическом порядке. Поисковые исключения
и проекты не ограничивают прямой просмотр сессии.

`viewport_height`/`viewport_width` предназначены для интерфейса: включают переменный
размер страниц под окно; единственное сообщение отдаётся полностью. Для автоматического
обхода используй обычные страницы без этих параметров.

Для контекста и сессии:

- `authors`: массив `user`, `agent`; к агенту относятся также тулы и конец хода.
  Пустой массив — никаких сообщений.
- `types`: массив `text`, `reasoning`, `tool`, `turn_end`; `text` включает Final.
  Пустой массив или отсутствие фильтра — все типы. Старый `final` ещё принимается.

Эти методы также принимают старый `categories`; для новых клиентов используй
`authors` и `types`. Потомки добавляются методом сессии; контекст остаётся вокруг
сообщения в его исходной переписке.

### `GET /api/final?id=123`

Ответ: `found`, `message_id` и, при успехе, `same_turn`.
При наличии turn ID ищется Final этого хода; иначе ближайший следующий
в той же сессии/файле. Сам текст получи через `/api/message`.

## Избранное

`GET /api/favorites` возвращает `sessions`: `session_id`, `agent`, `machine`,
`launch_project`, `project`, `title`, `started_at`, `created_at`.
Закладки и названия хранятся в базе и общие для браузеров и API-клиентов.

Изменения — `POST /api/favorites`, `Content-Type: application/json`:

```powershell
$body = @{ session_id = 'claude:UUID'; favorite = $true } | ConvertTo-Json
Invoke-RestMethod "$base/api/favorites" -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

| JSON-тело | Действие |
|---|---|
| `{"session_id":"claude:UUID","favorite":true}` | Добавить; повтор сохраняет имя и дату закладки |
| `{"session_id":"claude:UUID","favorite":false}` | Удалить |
| `{"session_id":"claude:UUID","title":"Моя сессия"}` | Переименовать существующую закладку |
| `{"session_id":"claude:UUID","title":""}` | Вернуть автоматическое имя по папке запуска |

Название — до 160 символов, без управляющих символов/переводов строк; пробелы по краям
удаляются. Ответ: `session_id`, `favorite`, `title`. Удаление и переименование — отдельные
операции. Переименование отсутствующей закладки возвращает 404.

## Состояние и справка

| Запрос | Данные |
|---|---|
| `GET /api/version` | Версия приложения |
| `GET /api/health` | Короткая проверка свежести и состояния источников |
| `GET /api/help` | Машиночитаемые методы, параметры и пример URL |
| `GET /api/status` | Счётчики, проекты, агенты, компьютеры, источники, последний импорт, состояние векторов |
| `GET /api/statistics` | Статистика всей базы и нормализованные токены/кеш/usage |

`/api/status` помогает подобрать точные пути и ID. `/api/statistics` не ограничивается
фильтрами поиска; отсутствующие в журналах usage-поля не следует считать нулём.

## Отмена и ошибки

Передай свой UUID при старте поиска как `request_id`. Из другого запроса отправь:

```powershell
Get-LogsApi '/api/search/cancel' @{ request_id = 'ТОТ-ЖЕ-UUID' }
```

`{"cancelled":true}` означает регистрацию отмены. Исходный запрос обычно завершается
HTTP 409. Проверка отмены происходит между операциями; текущий нативный вызов модели
может сначала закончиться. Для нового поиска используй новый UUID.

Ошибки возвращаются как `{"error":"Описание"}`:

| HTTP | Значение |
|---|---|
| 400 | Неверные параметры/JSON/UUID или неоднозначный ID сессии |
| 403 | Host/Origin не относится к приложению или запрос помечен cross-site |
| 404 | Запись, сессия, закладка для переименования или маршрут не найдены |
| 409 | Поиск отменён |
| 500 | Подробности внутренней ошибки записываются в `data/server.log` |
| 503 | База занята, превышено время либо недоступна модель/GPU |

Для клиента подходит timeout 60 секунд: поиск имеет общий лимит 45 секунд,
текстовые SQL-операции — более короткий. При отказе модели можно повторить запрос
в `words`/`substring`. Состояние источников и индекса проверь через `/api/status`.

## CLI и MCP

CLI работает напрямую с той же базой и возвращает JSON; HTTP-сервер ему не нужен:

```powershell
.\.venv\Scripts\python.exe -m scripts search 'mono' --mode words --agent claude --sort date_desc --limit 10
.\.venv\Scripts\python.exe -m scripts message 123 --start 0
.\.venv\Scripts\python.exe -m scripts context 123
.\.venv\Scripts\python.exe -m scripts final 123
.\.venv\Scripts\python.exe -m scripts session 'claude:UUID' --page 0
```

`python -m scripts --help` и `<команда> --help` перечисляют аргументы.
HTTP и CLI имеют разные наборы параметров; HTTP-возможности описаны выше.

Обновление базы: `python -m scripts refresh --max-seconds 240` возвращает JSON
с `import.source_results` (файлы/записи/время по источникам),
`vectors.machine_results` (сообщения/векторы по машинам) и `timings`.
Для чтения человеком добавь `--text`; ручной [скрипт](../scripts/refresh.ps1)
уже использует этот формат и дублирует его в `data/manual-refresh.log`.

MCP-адаптер доступен как локальный процесс только для чтения:

```powershell
.\.venv\Scripts\python.exe .\scripts\mcp_server.py
```

Он предоставляет `investigate_history`, `read_history_message`,
`read_history_context`, `history_index_health`. Подключение через stdio не требует
работающего веб-сервера и использует тот же индекс. Запускай адаптер через MCP-клиент,
а не вручную в консоли: он обменивается JSON-RPC по stdin/stdout и завершается,
когда клиент закрывает соединение. Чтобы использовать другую конфигурацию, задай
`AGENT_LOGS_CONFIG` абсолютным путём к JSON-файлу.

Те же операции без MCP:

```powershell
.\.venv\Scripts\python.exe -m scripts health
.\.venv\Scripts\python.exe -m scripts investigate 'перетаскивание окон' --limit 5
```
