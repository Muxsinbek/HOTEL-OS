# HotelOS

Digital Concierge для гостиниц. Гость сканирует QR в номере → открывается веб-приложение →
заявка (такси, трансфер, уборка, ресепшен, проблема в номере) уходит ресепшену в дашборд и в
Telegram-группу → гость видит статус.

**Состояние:** Phase 1 (скелет) + Phase 2 (база данных: схема, миграции, RLS, seed, тесты изоляции).

## Запуск

```bash
make init        # .env → build → up → роли БД → миграции → seed
```

`make init` в конце печатает логины персонала и QR-ссылки всех 10 номеров демо-отеля.
Показываются они **один раз**: в БД хранится только `sha256(token)`. Чтобы получить новые — `make seed-reset`.

<details>
<summary>Без make (Windows / PowerShell)</summary>

```bash
cp .env.example .env
docker compose build
docker compose up -d --wait
docker compose exec api python -m app.cli.db_bootstrap
docker compose exec api alembic upgrade head
docker compose exec api python -m app.cli.seed
docker compose exec api pytest -q
```
</details>

| Сервис | URL |
|---|---|
| Web (Next.js) | http://localhost:3000 |
| API (Swagger) | http://localhost:8000/docs |
| Liveness / Readiness | http://localhost:8000/api/v1/healthz · `/readyz` |
| Metrics | http://localhost:8000/metrics |
| PostgreSQL / Redis | localhost:5432 / localhost:6379 (только 127.0.0.1) |

## Команды

| | |
|---|---|
| `make db-bootstrap` | роли PostgreSQL и права на БД (идемпотентно, под суперпользователем) |
| `make migrate` / `make downgrade` | миграции (роль `hotelos_migrator`) |
| `make revision m="..."` | новая миграция autogenerate по моделям |
| `make seed` / `make seed-reset` | справочник услуг + демо-отель / пересоздать демо-отель |
| `make db-reset` | снести dev-БД и поднять заново (bootstrap → migrate → seed) |
| `make psql` / `make psql-app` | psql суперпользователем (видит всё) / ролью API (под RLS) |
| `make test` / `make lint` | pytest (отдельная БД `hotelos_test`) / ruff + tsc |

## База данных

### Роли

| Роль | Кто | Права |
|---|---|---|
| `postgres` (суперпользователь) | только `db-bootstrap` и тесты | всё; **RLS не действует** — API под ним не работает |
| `hotelos_migrator` | Alembic, seed | владелец БД и таблиц, DDL. RLS действует (`FORCE`) |
| `hotelos_app` | API в рантайме | только DML по явным `GRANT`; `NOSUPERUSER NOBYPASSRLS`, ничем не владеет |
| `hotelos_resolver` | никто (`NOLOGIN`) | владелец функций-резолверов, видит только строки поиска тенанта |

Роли создаёт `app/cli/db_bootstrap.py`, а **не** миграция: роли — объекты кластера (dev и test
живут в одном), пароли — секреты. Миграция `0002` выдаёт права и падает с понятной ошибкой, если
ролей нет или они обходят RLS. В проде bootstrap выполняет DBA/Terraform (или этот же скрипт как
one-off job с админскими кредами). У API-контейнера в проде не должно быть `POSTGRES_USER/PASSWORD`.

`/readyz` возвращает 503, если API подключён ролью с `SUPERUSER`/`BYPASSRLS`: такая
конфигурация молча отключила бы изоляцию.

### Мультитенантность

Shared database, shared schema, `hotel_id` во всех тенант-таблицах + PostgreSQL RLS:

```sql
ALTER TABLE rooms ENABLE ROW LEVEL SECURITY;
ALTER TABLE rooms FORCE ROW LEVEL SECURITY;          -- и для владельца таблицы
CREATE POLICY tenant_isolation ON rooms
  USING (hotel_id = app_current_hotel_id())
  WITH CHECK (hotel_id = app_current_hotel_id());
-- app_current_hotel_id() = NULLIF(current_setting('app.hotel_id', true), '')::uuid
```

Контекст не установлен → `NULL` → ноль строк (fail closed, а не «всё»).

В коде тенант ставится только через `TenantContext`:

```python
from app.core.tenancy import TenantContext
from app.db.session import get_session, tenant_session

# В роутере: тенант берётся из аутентификации (Phase 3/4 кладут его в request.state.tenant)
@router.get("/rooms")
async def list_rooms(session: Annotated[AsyncSession, Depends(get_session)]):
    return (await session.execute(select(Room))).scalars().all()   # WHERE hotel_id не нужен

# Вне HTTP (воркеры, скрипты)
async with tenant_session(TenantContext(hotel_id)) as session:
    ...
```

- `app.hotel_id` выставляется через `set_config('app.hotel_id', $1, true)` — это `SET LOCAL`,
  но с bind-параметром (у `SET` их нет). Значение живёт до конца транзакции, в пул соединение
  возвращается чистым.
- Выставляется в событии `after_begin` на **каждую** транзакцию сессии: `commit()` посреди
  обработчика не оставляет следующую транзакцию «без тенанта».
- `TenantRouter` — точка, где позже можно отправить тенанта в отдельную БД. Сейчас одна реализация,
  `SharedDatabaseRouter`.
- Ссылки внутри тенанта — **составные FK** `(hotel_id, room_id) → rooms(hotel_id, id)`: заявка
  отеля A физически не может сослаться на номер отеля B, даже при баге в коде.

### Поиск тенанта до аутентификации

Скан QR, cookie гостя, логин персонала, апдейт Telegram происходят **до** того, как известен
`hotel_id`, а все таблицы под RLS. Для этого есть узкие `SECURITY DEFINER` функции (владелец —
`hotelos_resolver`). Каждая принимает точный хеш или ключ и возвращает одну привязку:

| Функция | Вход → выход |
|---|---|
| `resolve_room_token(bytea)` | sha256 QR-токена → отель, номер (токен не отозван, номер и отель активны) |
| `resolve_guest_session(bytea)` | sha256 cookie → отель, сессия (не истекла, не отозвана) |
| `resolve_hotel_by_slug(text)` | slug → id активного отеля (логин персонала `/{slug}/login`) |
| `resolve_telegram_chat(bigint)` | chat_id группы → отель |

Python-обёртки лежат в `app/db/resolvers.py`. Прочитать таблицу через резолвер нельзя: нужен точный ключ.

### Схема

| Таблица | Тенант | Заметки |
|---|:-:|---|
| `hotels` | ✓ (`id`) | slug, таймзона, язык, `last_request_number` — счётчик «Заявка #42» |
| `staff_users` | ✓ | email уникален в пределах отеля, роль `staff_role` (hotel_admin, reception), argon2id |
| `rooms` | ✓ | |
| `room_tokens` | ✓ | только `sha256`, не больше одного активного токена на номер (частичный уникальный индекс) |
| `guest_sessions` | ✓ | только `sha256`, TTL 24 ч, ссылка на выдавший QR (массовый отзыв) |
| `service_types` | — | глобальный справочник, `form_schema` (JSON Schema). API — только `SELECT` |
| `hotel_services` | ✓ | какие услуги включены у отеля + настройки |
| `requests` | ✓ | `status request_status`, `payload jsonb`, CHECK `closed_at` ⇔ done/cancelled |
| `request_events` | ✓ | история; **append-only** (у API нет UPDATE/DELETE) |
| `telegram_chats` | ✓ | `chat_id` глобально уникален |
| `audit_log` | ✓ | **append-only** |

`hotel_id` стоит первым во всех составных индексах. PK — UUIDv7 (упорядочен по времени, хорошо
ложится в B-tree). У API нет INSERT/DELETE на `hotels` и UPDATE `slug`/`is_active`: онбординг и
блокировка отеля — операции платформы.

### Новая тенант-таблица — чек-лист

1. Модель с `TenantMixin`, ссылки на тенант-родителей — составными FK; импорт в `app/db/models.py`
   и в `TENANT_MODELS`.
2. `make revision m="..."` и проверить сгенерированное.
3. В той же миграции: `ENABLE` + `FORCE ROW LEVEL SECURITY`, политика `tenant_isolation`, `GRANT`
   для `hotelos_app`.
4. Добавить таблицу в `TENANT_TABLES` в `tests/conftest.py` и строку в фикстуру `_create_tenant`.

Если пропустить шаг 3 или 4, `test_rls_covers_every_tenant_table` упадёт.

## Тесты

`make test`: БД `hotelos_test` в том же кластере пересоздаётся на каждый прогон
(bootstrap → `alembic upgrade head`). Данные трёх отелей (A, B и неактивный C) лежат в **каждой**
тенант-таблице. Проверки идут ролью `hotelos_app`, то есть так же, как работает API.

- **Изоляция** (`test_tenant_isolation.py`): по каждой тенант-таблице SELECT без `WHERE hotel_id`,
  с явным `hotel_id` чужого отеля и без контекста → ни одной чужой строки. UPDATE/DELETE чужих
  строк затрагивают 0 строк, INSERT/перенос строки в чужой отель отбивается RLS, ссылка на чужой
  номер отбивается FK, `SET LOCAL` не утекает через пул. Плюс проверка по каталогу: у всех таблиц
  с `hotel_id` включены RLS + FORCE + политика, у `hotelos_app` нет обходных путей.
- **ORM/FastAPI** (`test_tenant_session.py`): `select(Model)` без фильтра, `session.get` чужого id,
  commit посреди запроса, конкурентные тенанты, откат при исключении и `HTTPException`, 401 без тенанта.
- **Резолверы**, **миграции** (модели = схема, `downgrade base` начисто), **seed**, **health**.

## Структура

```
backend/
  app/
    core/        config, tenancy (TenantContext), security (токены, argon2id), ids (uuid7)
    db/          base (Base, миксины), session (engine, tenant_session, get_session),
                 resolvers, models (реестр моделей)
    modules/     hotels, staff, rooms, guests, catalog, requests, telegram, audit
    cli/         db_bootstrap, seed
    api/v1/      health, router
  migrations/    0001 схема · 0002 RLS, гранты, резолверы
  tests/
frontend/        Next.js — статус-страница (Phase 1)
```

## Дальше

**Phase 3 — аутентификация персонала:** логин по `slug` + email + пароль, серверные сессии в Redis,
HttpOnly cookies, RBAC (hotel_admin / reception), установка `request.state.tenant`.
