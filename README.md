
# Тестовое задание: Backend-разработка сервиса загрузки документов

## 1. Цель

Разработать небольшой backend-сервис для загрузки, хранения и получения текстовых документов.

Задание основано на реальном наборе очищенных статей русскоязычной Википедии. Оно позволяет оценить навыки разработки backend-приложений, работы с данными, базами данных и проектирования API.

## 2. Входные данные

В директории `data/` находится файл `articles.jsonl` с 1000 записями.

Каждая строка файла представляет собой отдельный JSON-объект со следующими полями:

- `article_id` — уникальный идентификатор статьи;
- `title` — заголовок;
- `url` — ссылка на статью;
- `text` — текст статьи.

Пример записи:

```json
{
  "article_id": "5006938",
  "title": "Трифторид-иодид кремния",
  "url": "https://ru.wikipedia.org/wiki?curid=5006938",
  "text": "Трифторид-иодид кремния — неорганическое соединение..."
}
```

Данные уже очищены и подготовлены. Дополнительная очистка текста, лемматизация, токенизация, построение эмбеддингов и другие NLP-операции не требуются.

## 3. Основные требования

Необходимо реализовать backend-приложение, которое позволяет:

1. Загружать документы из JSONL-файла.
2. Проверять корректность входных данных и наличие обязательных полей.
3. Обрабатывать некорректные записи и фиксировать ошибки.
4. Сохранять документы в базе данных.
5. Получать документ по `article_id`.
6. Получать список документов с пагинацией.
7. Реализовать фильтрацию документов, например по заголовку.
8. Корректно обрабатывать повторную загрузку одного и того же файла: повторный запуск импорта не должен приводить к появлению дубликатов.

Для взаимодействия с приложением необходимо предусмотреть API или другой обоснованный интерфейс.

## 4. Технические требования

- Язык программирования и фреймворк можно выбрать самостоятельно.
- Для хранения данных использовать SQLite или PostgreSQL.
- Предусмотреть обработку ошибок и логирование основных операций.
- По возможности использовать транзакции при загрузке данных.
- Структура проекта должна быть понятной и разделять основные компоненты приложения.

## 5. Что должно быть в результате

Необходимо предоставить:

- исходный код проекта;
- инструкцию по установке и запуску;
- описание реализованных API-методов или интерфейса;
- описание структуры базы данных;
- тесты для основных сценариев, если они реализованы.

Проект должен запускаться локально по предоставленной инструкции.

## 6. Дополнительные вопросы

В README проекта или отдельном документе кратко ответьте на следующие вопросы:

1. Как бы вы изменили решение, если бы вместо 1000 документов нужно было загрузить 1 миллион?
2. Как организовать загрузку большого объёма данных, чтобы не загружать весь файл в оперативную память?
3. Как обеспечить восстановление загрузки после сбоя, не начиная обработку всего файла заново?
4. Какие узкие места могут возникнуть при увеличении объёма данных и как их выявлять?

## 7. Ограничения

- Не требуется реализовывать поисковую систему.
- Не требуется использовать нейросетевые модели, векторные базы данных или RAG.
- Не требуется выполнять NLP-обработку текста.
- Допускается использовать дополнительные библиотеки и инструменты по собственному усмотрению.

## 8. Срок выполнения

Ориентировочное время выполнения: неделя

---

# Реализация

Сервис на Python 3.13 + FastAPI, PostgreSQL 18, доступ к БД — напрямую через
асинхронный `psycopg` 3 (без ORM), миграции — Alembic. Управление зависимостями
и виртуальным окружением — `uv`.

## Стек

| Компонент | Решение |
|---|---|
| Язык | Python 3.13 |
| HTTP | FastAPI (`fastapi[standard]`), uvicorn |
| БД | PostgreSQL 18 (`postgres:18-alpine`), `psycopg[binary]` + `psycopg_pool` |
| SQL | Прямой параметризованный SQL, `unnest` + `ON CONFLICT` для bulk-upsert |
| Миграции | Alembic (SQLAlchemy используется только внутри Alembic) |
| Валидация | Pydantic v2 / pydantic-settings |
| Логи | structlog (JSON в проде), request_id, X-Request-ID |
| Тесты | pytest, pytest-asyncio, httpx, testcontainers, pytest-cov |
| Контейнер | multi-stage `python:3.13-alpine`, non-root, tini, healthcheck |

## Быстрый старт: Docker Compose

```bash
docker compose up --build
```

Поднимутся `db` (PostgreSQL 18) и `app`. При старте приложения автоматически
выполняется `alembic upgrade head`. Сервис доступен на `http://localhost:8000`,
Swagger — `http://localhost:8000/docs`.

Загрузка реального файла из задания:

```bash
curl -sS -F "file=@data/articles.jsonl;type=application/x-ndjson" \
  http://localhost:8000/api/v1/imports
```

Ответ — `202 Accepted` с `id` задачи; прогресс смотрите в
`GET /api/v1/imports/{id}`.

## Локальный запуск (без контейнера приложения)

```bash
cp .env.example .env          # DATABASE_URL уже указывает на localhost:5432
uv sync                       # создаст .venv на Python 3.13
docker compose up -d db       # только PostgreSQL
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

Миграции можно накатывать любой командой с `DATABASE_URL`:

```bash
DATABASE_URL=postgresql://app:app@localhost:5432/documents uv run alembic upgrade head
DATABASE_URL=postgresql://app:app@localhost:5432/documents uv run alembic downgrade base
```

Импорт без HTTP (тот же потоковый пайплайн, удобно для больших файлов):

```bash
uv run documents-cli import data/articles.jsonl
```

CLI создаёт такую же запись `import_jobs`, поэтому прогресс/ошибки видны через API.
Файлы вне `IMPORT_DIR` не удаляются после импорта.

## API

Базовый префикс — `/api/v1` (настраивается `API_PREFIX`). Ошибки возвращаются
единообразно:

```json
{"error": {"code": "article_not_found", "message": "article 'x' not found", "details": null}}
```

| Метод | Путь | Описание |
|---|---|---|
| GET | `/healthz` | liveness, без БД |
| GET | `/readyz` | readiness, `SELECT 1` через пул |
| POST | `/api/v1/imports` | multipart-загрузка JSONL, `202` + задача |
| GET | `/api/v1/imports` | список задач (`limit`, `offset`) |
| GET | `/api/v1/imports/{id}` | статус, прогресс, счётчики |
| GET | `/api/v1/imports/{id}/errors` | построчные ошибки импорта |
| GET | `/api/v1/articles` | список документов (`limit`, `offset`, `title`) |
| GET | `/api/v1/articles/{article_id}` | документ целиком, `404` если нет |

Примеры:

```bash
# загрузка
curl -sS -F "file=@data/articles.jsonl" http://localhost:8000/api/v1/imports

# статус задачи
curl -sS http://localhost:8000/api/v1/imports/<job_id>

# список с фильтром по заголовку (подстрока, регистронезависимо)
curl -sS "http://localhost:8000/api/v1/articles?limit=5&offset=0&title=кремн"

# документ
curl -sS http://localhost:8000/api/v1/articles/5006928

# ошибки импорта
curl -sS "http://localhost:8000/api/v1/imports/<job_id>/errors?limit=20&offset=0"
```

Ответ по задаче импорта:

```json
{
  "id": "01a232bd-5fca-7fda-92bc-cc27b37a229e",
  "status": "completed",
  "file_name": "articles.jsonl",
  "file_size": 4138322,
  "lines_processed": 1000,
  "counters": {"created": 1000, "updated": 0, "skipped": 0, "failed": 0},
  "progress": {"bytes_read": 4138322, "bytes_total": 4138322, "percent": 100.0},
  "attempts": 0,
  "error_message": null,
  "created_at": "...",
  "started_at": "...",
  "finished_at": "..."
}
```

Статусы: `pending` → `running` → `completed` | `completed_with_errors` | `failed`.

Список документов возвращает метаданные без `text` (тяжёлое поле отдаётся только
в детали). `total` считается через `count(*) OVER()`; при выходе за последнюю
страницу выполняется отдельный `count(*)`. `article_id` может содержать `/`:
деталь доступна как `/api/v1/articles/slash/id` (и в percent-encoded виде).

## Как работает импорт

1. `POST /api/v1/imports` потоково (чанки по 1 МБ) сохраняет файл в `IMPORT_DIR`,
   контролируя лимит `IMPORT_MAX_UPLOAD_BYTES` (по умолчанию 200 МБ). Создаётся
   задача `pending`, ответ `202` с `Location`.
2. Воркер `ImportJobManager` (in-process `asyncio.Queue`, конкурентность
   `IMPORT_WORKER_CONCURRENCY`, по умолчанию 1) забирает задачу и берёт
   session-level advisory lock `pg_try_advisory_lock(hashtextextended(job_id, 0))`, чтобы
   одну задачу не обработали два инстанса.
3. Файл читается построчно (`readline` в `asyncio.to_thread`), без загрузки в RAM.
   Строки валидируются Pydantic-схемой (обязательные поля, непустые
   `article_id`/`title`, `url` — http(s), `text` — строка). Дубли `article_id`
   внутри батча схлопываются (побеждает последняя запись).
4. Батч (`IMPORT_BATCH_SIZE`, по умолчанию 500 строк, и/или
   `IMPORT_BATCH_MAX_BYTES`, по умолчанию 8 МБ) пишется **одной транзакцией**:
   `INSERT ... ON CONFLICT (article_id) DO UPDATE` с
   `WHERE ... IS DISTINCT FROM` (неизменённые строки не перезаписываются) →
   ошибочные строки в `import_errors` → инкремент счётчиков и **checkpoint**
   (`bytes_read`, `last_line`) в `import_jobs`. Тип операции для каждой строки
   возвращается через `RETURNING (xmax = 0)`, поэтому счётчики корректны и при
   параллельном импорте с нескольких инстансов.
5. Итог: `completed`, либо `completed_with_errors`, если были некорректные
   строки. Temp-файл удаляется (кроме `IMPORT_KEEP_FILES=true`).

Повторный импорт того же файла не создаёт дубликатов: `created=0`,
`updated=0`, `skipped=N`. Если документ изменился — он обновится (`updated`).
Счётчики `created/updated` считаются по `xmax` из `RETURNING`, поэтому остаются
корректными даже когда один и тот же файл одновременно импортируют два
инстанса сервиса.

Сбой посреди файла не теряет прогресс: checkpoint коммитится вместе с данными,
поэтому при рестарте задача перезапускается с последней закоммиченной строки.
После `MAX_JOB_ATTEMPTS` (по умолчанию 3) задача помечается `failed`.

Если недоступна сама БД, импорт не помечается `failed` и не расходует попытки:
задача перевзводится в очередь с экспоненциальной задержкой (до 30 с) и
продолжается с checkpoint, как только БД вернулась. `attempts` отражает только
сохранённые неудачные попытки обработки документа, а не сбои инфраструктуры.

Валидация ошибок: пустые строки, битый JSON, не-объект, неверные типы, отсутствие
обязательных полей, невалидный URL, NUL-символы в полях, слишком длинная строка
(`IMPORT_MAX_LINE_BYTES`) — всё попадает в `import_errors` с номером строки и
фрагментом исходной строки (до 2 КБ), импорт продолжается. Текст документа
(`text`) сохраняется как есть, без trim; `article_id`, `title` и `url` лишь
освобождаются от случайных пробелов по краям. `article_id` ограничен 256
символами, `title` — 4096, `url` — 2048; `raw_line` в ошибках обрезается до
512 байт.

## Структура БД

```sql
-- документы
articles(
  article_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  text TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
-- GIN-индекс pg_trgm для ILIKE '%...%' по заголовку
CREATE INDEX articles_title_trgm_idx ON articles USING gin (title gin_trgm_ops);

-- задачи импорта
import_jobs(
  id UUID PRIMARY KEY DEFAULT uuidv7(),   -- PostgreSQL 18+
  status TEXT NOT NULL CHECK (...),
  file_name TEXT, file_path TEXT, file_size BIGINT,
  bytes_read BIGINT, last_line BIGINT,      -- checkpoint
  lines_processed BIGINT,
  created_count BIGINT, updated_count BIGINT,
  skipped_count BIGINT, failed_count BIGINT,
  attempts INT, error_message TEXT,
  created_at TIMESTAMPTZ, started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ
)
CREATE INDEX import_jobs_status_idx ON import_jobs (status);

-- построчные ошибки
import_errors(
  id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  job_id UUID NOT NULL REFERENCES import_jobs(id) ON DELETE CASCADE,
  line_number BIGINT NOT NULL,
  raw_line TEXT, error TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
CREATE INDEX import_errors_job_idx ON import_errors (job_id, line_number);
```

Требования к PostgreSQL: версия 18+ (используется нативный `uuidv7()`) и
возможность создать расширение `pg_trgm`.

## Конфигурация

Все параметры читаются из env / `.env` (см. `.env.example`):
`DATABASE_URL`, `APP_ENV`, `LOG_LEVEL`, `LOG_JSON`, `API_PREFIX`,
`DB_POOL_MIN_SIZE`, `DB_POOL_MAX_SIZE`, `DB_STATEMENT_TIMEOUT_MS`,
`IMPORT_DIR`, `IMPORT_BATCH_SIZE`, `IMPORT_MAX_UPLOAD_BYTES`,
`IMPORT_MAX_LINE_BYTES`, `IMPORT_BATCH_MAX_BYTES`, `IMPORT_WORKER_CONCURRENCY`,
`IMPORT_KEEP_FILES`, `IMPORT_RETRY_DELAY`, `IMPORT_DB_TIMEOUT`,
`IMPORT_ORPHAN_AGE_SECONDS`, `MAX_JOB_ATTEMPTS`.
Дополнительно: `DB_POOL_TIMEOUT` (ожидание соединения из пула),
`DB_CONNECT_TIMEOUT`, keepalive-параметры — чтобы падение БД не подвешивало
воркер и HTTP-запросы на минуты. `DB_POOL_MAX_SIZE` должен быть не меньше
`IMPORT_WORKER_CONCURRENCY + 2` (одно соединение на advisory lock воркера,
одно на батч, одно в запасе для API) — конфигурация проверяется при старте.

## Тесты и покрытие

```bash
uv run pytest                        # unit + integration, gate покрытия 80%
uv run pytest -m "not integration" --no-cov   # быстрый unit-only прогон без Docker
uv run ruff check . && uv run ruff format --check .
```

Интеграционные тесты помечены `@pytest.mark.integration`, сами поднимают
`postgres:18-alpine` через testcontainers, накатывают Alembic и чистят таблицы
между тестами. Итоговое покрытие — **94.2%** строк/ветвей по `src/app`
(133 теста, порог 80% зашит в `pyproject.toml`).

Тестами покрыты: парсер и валидация (включая NUL, суррогаты, UTF-16 и глубокую
вложенность JSON), батчи/чекпоинты/резюм импорта, retry и advisory lock,
идемпотентность и обновление документов, пагинация и фильтры, ошибки API,
health/readiness, CLI. Миграция `upgrade head` проверяется на реальном
PostgreSQL 18 в интеграционных тестах; `downgrade base`/повторный `upgrade`
проверены вручную.

## Структура проекта

```
src/app/
  main.py            # create_app, lifespan (pool, manager)
  config.py          # Settings
  logging.py         # structlog
  cli.py             # typer: import FILE
  api/               # deps, errors, middleware, routes/{health,articles,imports}
  db/                # pool, articles (чтение), jobs (задачи/батчи), locks
  services/          # parser, importer, job_manager, models, ports
  schemas/           # pydantic-схемы запросов/ответов
migrations/          # Alembic, 0001_initial
tests/unit           # без БД
tests/integration    # testcontainers + PostgreSQL 18
```

## Принятые решения и ограничения

- ORM не используется: только SQL через psycopg. SQLAlchemy присутствует как
  транзитивная зависимость Alembic и не участвует в рантайме приложения.
- Импорт — фоновая задача внутри процесса (без брокера). Для нескольких
  инстансов безопасность обеспечивает advisory lock; для промышленного
  масштаба стоит вынести очередь в Redis/arq или Celery.
- Аутентификации нет — вне рамок задания.
- HTTP-запросы и импорт ограничены таймаутами БД (`DB_POOL_TIMEOUT`,
  `IMPORT_DB_TIMEOUT`); при недоступной БД API отвечает `503`, а задача импорта
  переходит в retry и не блокирует воркер.
- Нет удаления/редактирования документов и отмены импорта.
- URL валидируется как http(s), но хранится в том виде, в котором пришёл
  (без нормализации Pydantic).
- `updated_at` меняется только при реальном изменении полей.
- Список документов отдаётся без текста.
- Число строк в `import_errors` на задачу не ограничено; `raw_line` хранится до
  512 байт. Для очень больших «грязных» файлов это стоит ограничивать на уровне
  эксплуатации.
- При старте удаляются осиротевшие файлы импорта старше
  `IMPORT_ORPHAN_AGE_SECONDS` (по умолчанию 1 час), на которые не ссылается ни
  одна незавершённая задача. Периодического sweeper'а и lease/heartbeat для
  задач нет: восстановление `pending/running` происходит при рестарте, а
  advisory lock защищает от параллельной обработки.

## Ответы на вопросы из раздела 6

**1. Что изменится при 1 млн документов?**
Потоковая обработка останется, но появятся: батчи 1–5 тыс. строк, загрузка в
`UNLOGGED` staging-таблицу через `COPY` и один merge-запрос вместо `unnest` на
каждый батч; несколько воркеров с партиционированием файла по диапазонам
байт/строк (каждый со своим advisory lock); отложенное создание GIN-индекса на
время импорта; `synchronous_commit=off` и увеличенный `maintenance_work_mem`
на время загрузки; отдельный пул соединений для импорта и API; вынос очереди
из процесса (Redis + arq/Celery). API, схема и идемпотентный upsert не меняются.

**2. Как не загружать весь файл в память?**
Файл читается бинарно построчно (`readline` с лимитом) в отдельном потоке,
буфер ограничен одним батчем; JSON парсится батчами; запись идёт порциями с
checkpoint. Backpressure естественный: следующий батч читается после коммита
предыдущего. `readlines()`, `json.load(open(...))` и чтение целиком не
используются.

**3. Как восстановить загрузку после сбоя?**
В одной транзакции с батчем сохраняются `bytes_read` (смещение после последней
строки батча), `last_line` и счётчики. При старте сервис выбирает задачи в
`pending/running`, берёт advisory lock и делает `seek(bytes_read)`, продолжая
со следующей строки. Upsert идемпотентен, поэтому повторная обработка
пограничного батча не создаёт дублей. Число попыток ограничено
`MAX_JOB_ATTEMPTS`, после чего задача `failed` с текстом ошибки.

**4. Узкие места при росте объёма и как их выявлять.**
- Запись: WAL/fsync, обслуживание GIN-индекса, TOAST для больших текстов,
  bloat и autovacuum после массовых upsert. Смотреть `pg_stat_io`,
  `pg_stat_user_tables`, `pg_stat_progress_vacuum`, `EXPLAIN (ANALYZE, BUFFERS)`.
- Чтение: `offset`-пагинация на больших смещениях и `count(*)`; лечится
  keyset-пагинацией и кэшированием total.
- Соединения: насыщение пула и очередь ожидания — метрики `psycopg_pool`
  (`pool_available`, `requests_waiting`) и `pg_stat_activity`.
- Приложение: блокировка event loop парсингом — уже вынесено в поток;
  отслеживать время батча, строки/сек и лаг job-очереди по логам/метрикам.
- Диагностика: `pg_stat_statements`, slow-query log, `pg_stat_activity`,
  профиль батчей в structlog, при необходимости Prometheus/Grafana.
