# HotelOS

Digital Concierge для гостиниц. Гость сканирует QR в номере → открывается веб-приложение →
заявка (такси, трансфер, уборка, ресепшен, проблема в номере) уходит ресепшену в дашборд и в
Telegram-группу → гость видит статус.

**Состояние:** Phase 1 (скелет) · Phase 2 (БД: схема, миграции, RLS, seed) · Phase 3 (аутентификация
и авторизация персонала) · Phase 4 (номера, QR-таблички, услуги, управление персоналом).

## Запуск

```bash
make init        # .env → build → up → роли БД → миграции → seed
```

`make init` в конце печатает логины персонала и QR-ссылки всех 10 номеров демо-отеля.
Показываются они **один раз**: в БД хранится только `sha256(token)`. Чтобы получить новые — `make seed-reset`.

Вход персонала: http://localhost:3000/demo/login — `admin@demo.hotelos.uz` или `reception@demo.hotelos.uz`,
пароль из `SEED_STAFF_PASSWORD` (в `.env.example` — `demo-password-2026`). Под `hotel_admin` в
навигации появляются «Номера и QR», «Услуги», «Сотрудники».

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
| Web (Next.js) | http://localhost:3000 · вход персонала `/{slug}/login` |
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
| `staff_users` | ✓ | email уникален в пределах отеля, роль `staff_role` (hotel_admin, reception), argon2id, `failed_attempts`/`locked_until` |
| `rooms` | ✓ | |
| `room_tokens` | ✓ | только `sha256`, не больше одного активного токена на номер (частичный уникальный индекс) |
| `guest_sessions` | ✓ | только `sha256`, TTL 24 ч, ссылка на выдавший QR (массовый отзыв) |
| `service_types` | — | глобальный справочник, `form_schema` (JSON Schema). API — только `SELECT` |
| `hotel_services` | ✓ | какие услуги включены у отеля + настройки |
| `requests` | ✓ | `status request_status`, `payload jsonb`, CHECK `closed_at` ⇔ done/cancelled |
| `request_events` | ✓ | история; **append-only** (у API нет UPDATE/DELETE) |
| `telegram_chats` | ✓ | `chat_id` глобально уникален |
| `audit_log` | ✓ | **append-only**; `ip_hash` (HMAC), не сырой IP |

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

## Аутентификация персонала

Только персонал; гостевой вход по QR — отдельная фаза. Никакого JWT: серверные сессии в Redis,
отзыв мгновенный.

### Как это работает

```
POST /auth/login {hotel_slug, email, password}
  → resolve_hotel_by_slug (до тенанта) → tenant_session(отель) → argon2id verify
  → Redis: staff_session:{sha256(sid)} + staff_sessions:{staff_user_id}
  → Set-Cookie: hs_session (HttpOnly) + csrf_token

Каждый защищённый запрос (зависимости уровня роутера, строго в этом порядке):
  get_current_staff         cookie → Redis → сверка с БД (сотрудник и отель активны, роль)
                            → request.state.tenant = TenantContext(hotel_id)
  require_password_changed  временный пароль не сменён → 403 password_change_required
                            (только /staff/**, /admin/**)
  csrf_protect              POST/PUT/PATCH/DELETE: X-CSRF-Token == cookie == HMAC(сессии)
  staff_rate_limit          120/мин на сессию
  require_roles(...)        для /admin/** — только hotel_admin
```

**Временный пароль нужно сменить.** Пароль, выданный администратором (создание сотрудника
или сброс), ставит `must_change_password`. Флаг снимается только успешным
`/auth/password/change`. До этого сессия пускает лишь в `/auth/me`, `/auth/password/change`,
`/auth/logout` и `/auth/logout-all` (`SESSION_GUARD`), всё остальное — 403
`password_change_required`. Фронт после входа сразу ведёт на `/{slug}/password`.
- Причина: временные пароли пересылают в рабочих чатах и не меняют.
- Выход оставлен доступным: иначе на общем компьютере ресепшена оставалась бы живая сессия
  человека, который не стал менять пароль.

Роль берётся **из БД** на каждом запросе, а не из сессии: понижение роли или деактивация
действуют сразу. Деактивированный сотрудник получает 401 на следующем же запросе, и все его
сессии удаляются.

### Эндпоинты

| | | Доступ |
|---|---|---|
| `POST /api/v1/auth/login` | вход; ставит cookies | публично; 10/мин на IP, 5/мин на (отель, email) |
| `POST /api/v1/auth/logout` | удалить текущую сессию | сессия + CSRF |
| `POST /api/v1/auth/logout-all` | удалить все сессии пользователя → `{revoked_sessions}` | сессия + CSRF |
| `GET  /api/v1/auth/me` | профиль, отель, роль, сроки сессии | сессия |
| `POST /api/v1/auth/password/change` | новый пароль; остальные сессии удаляются, текущая живёт | сессия + CSRF, 5/15 мин |
| `GET  /api/v1/staff/rooms` | номера отеля | любая роль |
| `GET  /api/v1/admin/staff` | сотрудники отеля | `hotel_admin` |
| `POST /api/v1/admin/staff/{id}/deactivate` | деактивировать + удалить его сессии | `hotel_admin` + CSRF |

Новая ручка под `/api/v1/staff/**` или `/api/v1/admin/**` получает guard автоматически, от роутера.
Писать проверку в хендлере не нужно:

```python
@router.get("/requests")
async def list_requests(session: Annotated[AsyncSession, Depends(get_session)]):
    ...   # тенант уже установлен, RLS отфильтрует чужое

@router.post("/something", dependencies=[Depends(require_roles("hotel_admin"))])
```

### Сессии и cookies

| | |
|---|---|
| sid | 256 бит, base64url. В Redis, логах и коде после разбора cookie — только `sha256(sid)` |
| `staff_session:{sha256}` | JSON `{staff_user_id, hotel_id, role, created_at, absolute_expires_at, ip_hash, ua_hash}` |
| TTL | idle 12 ч (продлевается не чаще раза в минуту), absolute 30 дней |
| `staff_sessions:{staff_user_id}` | SET сессий пользователя → logout-all, смена пароля, деактивация; протухшие члены вычищаются |
| `hs_session` | HttpOnly, SameSite=Strict, Path=/, Secure вне `local`, Max-Age = absolute TTL |
| `csrf_token` | не HttpOnly (фронт читает и шлёт в `X-CSRF-Token`); `/auth/me` восстанавливает его |

**CSRF — signed double submit.** Токен = `HMAC(SECRET_KEY, sha256(sid))`. Наивный double submit
(«заголовок равен cookie») обходится подброшенной cookie с соседнего поддомена. Здесь подбросить
можно только токен своей сессии, к чужой он не подойдёт. Логин CSRF-токена не требует: сессии
ещё нет, тело — только JSON (простая HTML-форма его не отправит), CORS разрешает один origin.

### Перебор и user enumeration

- Неверный пароль, несуществующий email, неактивный сотрудник, неактивный или несуществующий
  отель — **один и тот же** ответ `401 invalid_credentials`. Во всех случаях выполняется ровно
  одна проверка argon2: настоящая или против dummy-хеша.
- **Задержка вместо блокировки** (`app/modules/auth/throttle.py`). Перед проверкой пароля сервер
  ждёт 0 / 1 / 2 / 4 / 8 с — по числу неудач подряд с пары (аккаунт, IP). Потолок 8 с, сброс
  после успешного входа или через 15 минут без неудач. Ресепшен, который ночью трижды
  промахнулся по раскладке, подождёт пару секунд, но не будет заблокирован. Автоматике задержка
  дорога, а обойти её параллельными запросами не дают rate limit'ы.
- **Блокировка аккаунта — только при распределённой атаке:** ≥ 20 неудач за час с ≥ 3 разных
  IP → `401 account_locked` на 15 минут (`locked_until`). Во время блокировки пароль не
  проверяется вовсе. Снимается сама или `hotel_admin`'ом (`POST /admin/staff/{id}/unlock`).
- **`hotel_admin` строже:** 5 неудач подряд → блокировка на 15 минут (счётчик `failed_attempts`
  в БД; успешный вход его обнуляет). Его аккаунт не нужен круглосуточно. **Снаружи такая
  блокировка неотличима от обычной неудачи**: тот же `invalid_credentials` (даже на верный
  пароль), та же ступень лестницы задержек, та же проверка argon2. Иначе мгновенный
  `account_locked` выдавал бы, что email принадлежит администратору. Сам администратор узнаёт
  о блокировке от другого админа (`locked_until` в списке сотрудников) или ждёт 15 минут.
- Задержки и распределённая блокировка считаются по паре (slug, email), **независимо от того,
  существует ли аккаунт**. Метка распределённой блокировки в Redis одна для всех аккаунтов,
  существующих и нет. Иначе поведение выдавало бы, какие email есть в системе.
- argon2id `t=3, m=64 MiB, p=4` выполняется в пуле потоков: event loop не блокируется. Одновременно
  не больше `ARGON2_MAX_CONCURRENCY` вызовов (память), и всегда вне транзакции БД (пул соединений).
  Хеш со старыми параметрами пересчитывается при успешном входе.
- IP, User-Agent и email в Redis и аудите — это `HMAC(SECRET_KEY, …)`. Голый sha256 от IPv4
  обратим перебором за минуты.

### Пароли

Минимум 10 символов, максимум 128. Спецсимволы не требуются (NIST SP 800-63B). Запрещены: пароли из
`app/core/password_denylist.txt` (без учёта регистра), email или его локальная часть, текущий пароль.
Denylist: ~9 100 паролей длиной от 10 символов из NCSC top-100k (выборка Have I Been Pwned,
через SecLists, MIT) плюс контекстные (раскладки, `tashkent2026`, `reception123`…).

### Ошибки

Всегда `{"error": {"code", "message", "details"}}`:

| HTTP | code |
|---|---|
| 401 | `invalid_credentials`, `account_locked` (+ `Retry-After`), `not_authenticated` (+ удаление cookies) |
| 400 | `invalid_credentials` — неверный текущий пароль при смене (сессия при этом валидна) |
| 403 | `csrf_failed`, `forbidden`, `password_change_required` |
| 404 / 409 | `not_found`, `conflict` |
| 422 | `validation_error` (без эха присланных значений — там бывают пароли), `weak_password` (`details.reasons`) |
| 429 | `rate_limited` (+ `Retry-After`) |
| 500 | `internal_error` |

### Аудит

`audit_log`: `staff.login.success`, `staff.login.failed` (`reason`: `bad_password`, `unknown_email`,
`inactive_user`, `locked`), `staff.locked` (`reason`: `distributed_attack`,
`admin_failed_attempts`), `staff.logout`, `staff.logout_all`,
`staff.password_changed`, `staff.deactivated`. Email — маска и HMAC, IP — `ip_hash`. Попытки входа в
несуществующий или неактивный отель в аудит не попадают (писать некуда), только в лог.

### Фронтенд и прокси

Браузер ходит в API через тот же origin: Next.js проксирует `/api/*` → API (`next.config.mjs`).
Поэтому cookies first-party, `csrf_token` читается из JS, CORS не нужен. Страницы:
`/{slug}/login` и `/{slug}/app` (серверная проверка через `/auth/me`, редирект на логин при 401).

**Прод:** `/api` должен идти с reverse proxy **прямо в API**, не через Next: rewrite Next не
передаёт `X-Forwarded-For`, и все клиенты попали бы в один per-IP лимит. У API задать
`FORWARDED_ALLOW_IPS` = адреса прокси (в dev стоит `*`, порт API открыт только на 127.0.0.1).

### Проверка руками

```bash
curl -c jar -X POST localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"hotel_slug":"demo","email":"reception@demo.hotelos.uz","password":"demo-password-2026"}'
curl -b jar localhost:8000/api/v1/auth/me                      # 200: профиль + отель demo
curl -b jar localhost:8000/api/v1/admin/staff                  # 403 forbidden (reception)
curl -b jar -X POST localhost:8000/api/v1/auth/logout          # 403 csrf_failed
curl -b jar -X POST localhost:8000/api/v1/auth/logout \
  -H "X-CSRF-Token: $(awk '$6=="csrf_token"{print $7}' jar)"   # 204
curl -b jar localhost:8000/api/v1/auth/me                      # 401 not_authenticated
```

### Переменные окружения

| | |
|---|---|
| `SECRET_KEY` | **обязателен**; HMAC для CSRF и хешей IP/UA/email. Вне `local` — случайный, ≥ 32 символов |
| `SESSION_IDLE_TTL_SECONDS` / `SESSION_ABSOLUTE_TTL_SECONDS` | 43200 / 2592000 |
| `ARGON2_TIME_COST` / `ARGON2_MEMORY_COST_KIB` / `ARGON2_PARALLELISM` | 3 / 65536 / 4 |
| `ARGON2_MAX_CONCURRENCY` | 4 — одновременных хеширований на процесс (×64 MiB RAM) |
| `LOGIN_DELAY_CAP_SECONDS` / `LOGIN_DELAY_RESET_SECONDS` | 8 / 900 — задержка по (аккаунт, IP) |
| `LOGIN_ATTACK_WINDOW_SECONDS` / `_MIN_FAILURES` / `_MIN_IPS` | 3600 / 20 / 3 — распределённая атака |
| `LOGIN_ADMIN_MAX_FAILED_ATTEMPTS` / `LOGIN_LOCK_SECONDS` | 5 / 900 |

## Админка отеля

Всё под `/api/v1/admin/**`: только `hotel_admin`, guard и CSRF от роутера (см. выше). Каждое
изменение пишется в `audit_log`. Объект чужого отеля для RLS не существует, поэтому ответ — 404.
Миграция не понадобилась: хватило таблиц и грантов Phase 2–3.

### Номера и QR

| | |
|---|---|
| `GET /admin/rooms` | номера + дата выпуска активного QR (`qr_issued_at`, `null` — QR нет) |
| `POST /admin/rooms` | один номер `{number, floor?}` |
| `POST /admin/rooms/bulk` | `{numbers: "101-120, 201–220, A01-A12, 301", floor?}` → `{created, skipped}` |
| `PATCH /admin/rooms/{id}` | номер, этаж, `is_active` (выключение гасит QR и живые гостевые сессии) |
| `DELETE /admin/rooms/{id}` | только без истории (сессий гостей и заявок), иначе 409 — выключайте |
| `POST /admin/rooms/{id}/token` | выпустить/перевыпустить QR → `{token, url}` (один раз) |
| `DELETE /admin/rooms/{id}/token` | отозвать QR + сессии гостей, выданные по нему |
| `POST /admin/rooms/qr-plates` | `{room_ids?, rotate?}` → PDF: A4, 4 таблички A6 на лист; `X-Print-Job-Id` |
| `GET /admin/rooms/qr-plates` | задания печати за 24 ч (без токенов) |
| `GET /admin/rooms/qr-plates/{job_id}/pdf` | тот же PDF ещё раз, без ротации (в течение 24 ч) |

- **Печать = выпуск.** В БД только `sha256(token)`, поэтому напечатать можно лишь только что
  выпущенный QR. `rotate: false` (по умолчанию) печатает номера без активного QR. `rotate: true`
  перевыпускает QR выбранных номеров, и старые таблички перестают работать. В UI для этого
  отдельная кнопка с подтверждением.
- **Окно повторной печати — 24 часа.** Принтер зажевал листы, файл закрыли — перевыпускать QR
  нельзя, часть табличек уже наклеена. Поэтому после печати токены задания лежат в
  Redis (`qr_print_job:{id}`, TTL 24 ч), и тот же PDF скачивается повторно без ротации.
  - **Токены зашифрованы (AES-GCM).** TTL не помогает: Redis пишет AOF/RDB, дампы уезжают в
    бэкапы и реплики и живут там дольше суток — свойство «рабочих QR нет нигде, кроме стены»
    формально сохранялось бы, а фактически нет. Ключ (`PRINT_TOKEN_KEY`) в Redis не попадает,
    поэтому его дамп сам по себе бесполезен. AAD привязывает шифротекст к заданию и номеру:
    переставить блоб в другое задание нельзя. Сменили ключ — задания просто перестают
    читаться (404), печать при этом работает.
  - В БД по-прежнему только `sha256`.
  - В повторный PDF попадают только QR, которые всё ещё действуют. Перевыпущенные, отозванные
    и номера выключенных комнат выпадают (`X-Excluded-Count`), мёртвых табличек не будет.
  - Повторное скачивание — отдельное событие `qr_plates.redownloaded` в аудите.
  - Задание видит только `hotel_admin` своего отеля.
  - `PRINT_REPRINT_ENABLED=false` выключает окно целиком: печать остаётся, задания не
    сохраняются (`X-Print-Job-Id` не отдаётся), обе ручки заданий отвечают 409
    `reprint_disabled`.
- Табличка: отель, номер, QR (уровень коррекции M), инструкция на en/ru/uz, ссылка текстом на
  случай нечитаемого QR. Шрифт DejaVu (`fonts-dejavu-core` в образе) нужен для кириллицы и
  узбекской латиницы. Рендер идёт в пуле потоков.
- **Диапазоны:**
  - через запятую, `;` или перевод строки; дефис или тире;
  - префикс справа можно не повторять (`A1-12`);
  - ведущие нули сохраняются (`A01-A12`);
  - до 500 номеров за раз.
  Номер с дефисом между цифрами (`10-2`) читается как диапазон — такие заводятся по одному.
  Этаж выводится из номера (`305 → 3`, `1204 → 12`), если не задан явно.

### Выезд гостя

`POST /staff/rooms/{id}/checkout` — гасит все живые гостевые сессии номера, QR не трогает.
Доступен любому сотруднику (в дашборде — кнопка в карточке номера), пишется в `audit_log`
как `room.checkout` с числом отозванных сессий.

- Ротация QR для выезда не годится: таблички наклеены, а выезды каждый день.
- Сессии **не** отзываются автоматически при появлении новой: в номере живут вдвоём, и второй
  телефон законный. Только явное действие персонала.
- TTL 24 часа остаётся страховкой, если кнопку не нажали. Но повторный скан продлевает сессию,
  так что у гостя, живущего неделю, она не протухнет — и это правильно.
- Утечки данных между гостями нет и без кнопки: заявки привязаны к `guest_session_id`, новый
  гость чужих не видит. Кнопка закрывает другое — выехавший перестаёт создавать заявки.

### Услуги

`GET /admin/services` — весь справочник с `is_enabled`/`sort_order` отеля (нет строки в
`hotel_services` — услуга выключена). `PUT /admin/services/{code}` `{is_enabled, sort_order?}` —
upsert в `hotel_services`.

### Сотрудники

| | |
|---|---|
| `GET /admin/staff` | список (+ `failed_attempts`, `locked_until`) |
| `POST /admin/staff` | `{email, full_name, role, locale?, password?}`; без пароля — сгенерированный 16-символьный, в ответе **один раз** |
| `PATCH /admin/staff/{id}` | имя, роль, язык; роль действует со следующего запроса (читается из БД) |
| `POST /admin/staff/{id}/deactivate` · `/activate` | выключение завершает все сессии сотрудника |
| `POST /admin/staff/{id}/unlock` | снять блокировку входа: в БД **и** состояние защиты от перебора в Redis |
| `POST /admin/staff/{id}/reset-password` | новый пароль (или сгенерированный), все сессии завершаются, блокировка снимается |

- В отеле всегда остаётся хотя бы один активный `hotel_admin`. Понизить или выключить последнего
  нельзя (409): платформенных ролей пока нет, восстановить доступ было бы некому.
- Себя нельзя выключить и сбросить себе пароль через админку (для этого `/auth/password/change`).
- Разблокировка чистит и окно распределённой атаки. Иначе первая же опечатка после
  разблокировки тут же заблокировала бы аккаунт снова.
- Почты нет, поэтому временный пароль админ передаёт лично. При первом входе сотрудник обязан
  задать свой (`must_change_password`, см. «Аутентификация персонала»). Флаг ставится и на
  пароль, который админ задал сам: его знает не только сотрудник.

| Переменная | По умолчанию |
|---|---|
| `PDF_FONT_REGULAR` / `PDF_FONT_BOLD` | `/usr/share/fonts/truetype/dejavu/DejaVuSans{,-Bold}.ttf` |
| `QR_PRINT_JOB_TTL_SECONDS` | 86400 — окно повторной загрузки PDF |
| `PRINT_TOKEN_KEY` | пусто — ключ AES-GCM выводится из `SECRET_KEY`; свои 32 байта (base64url/hex) можно ротировать отдельно |
| `PRINT_REPRINT_ENABLED` | `true`; `false` — окно повторной печати выключено |

## Гость и заявки

Сценарий целиком: гость сканирует QR в номере → страница меняет токен на гостевую сессию →
гость выбирает услугу и отправляет заявку → ресепшен ведёт её по статусам → гость видит историю.
Всё под `/api/v1/guest/**` (гость) и `/api/v1/staff/requests` (персонал).

### Гостевая сессия

QR-токен номера постоянный (до ротации) и висит на стене — наружу он дальше скана не ходит:
`POST /guest/sessions` меняет его на сессию, и вся дальнейшая работа идёт по cookie, которую
можно погасить отдельно от таблички.

| | |
|---|---|
| `POST /guest/sessions` | публичная: `{token, locale?}` → отель, номер, срок сессии + cookies |
| `GET /guest/me` | контекст текущей сессии |
| `GET /guest/services` | услуги, **включённые этим отелем**, в его порядке, со схемой формы |

- Сессия живёт в БД (`guest_sessions`), а не в Redis: на неё ссылаются заявки (составной FK),
  и список «мои заявки» должен переживать перезапуск Redis. TTL — 24 часа.
- Cookies `hg_session` (HttpOnly, в БД только sha256) и `hg_csrf` (читает страница).
  Имена отличаются от персонала (`hs_session`/`csrf_token`): на планшете ресепшена обе сессии
  живут в одном браузере.
- CSRF — тот же подписанный double-submit, что у персонала: `HMAC(SECRET_KEY, sha256(токен))`.
  Совпадения заголовка с cookie мало, подпись проверяется тоже.
- Повторный скан того же номера **продлевает** сессию, а не заводит новую (иначе гость терял бы
  свои заявки). Скан другого номера — всегда новая сессия: заявки соседа его не касаются.
- Сессию гасит всё, что гасит номер: ротация и отзыв QR, выключение номера, конец срока,
  блокировка отеля. Ответ — 401 `not_authenticated` с удалением cookies.
- Поиск сессии по cookie идёт через `SECURITY DEFINER`-резолвер: тенант ещё неизвестен, а RLS
  включён (см. «Поиск тенанта до аутентификации»).

### Заявка

| | |
|---|---|
| `POST /guest/requests` | `{service_code, payload, locale?}` + заголовок `Idempotency-Key` |
| `GET /guest/requests` | заявки **своей** сессии, новые сверху |
| `GET /guest/requests/{id}` | заявка + история смен статуса |
| `POST /guest/requests/{id}/cancel` | отмена, пока заявку не взяли в работу |
| `GET /staff/requests?scope=open\|closed\|all&limit=` | лента ресепшена: открытые — старые сверху |
| `GET /staff/requests/{id}` | заявка + полный след событий с именами сотрудников |
| `POST /staff/requests/{id}/transitions` | `{to_status, comment?}` |

- `payload` проверяется по `service_types.form_schema` (JSON Schema 2020-12) — той же схеме,
  по которой страница рисует форму. Лимит 4 КиБ и обязательное смещение в `date-time`:
  «такси в 06:30» без зоны — разное время для гостя и для отеля.
- Номер заявки (`«Заявка #42»`) выдаёт счётчик отеля `UPDATE ... RETURNING`: номера идут по
  порядку и без дыр, параллельные заявки одного отеля сериализуются на строке отеля.
- Услуга должна быть включена у отеля, иначе 422 `service_unavailable`.

### Idempotency-Key

Обязателен на создании заявки (8–64 символа `A-Za-z0-9_.:-`), иначе 400
`idempotency_key_required`. Мобильная сеть отваливается, клиент повторяет запрос — второй таксист
отелю не нужен.

- Повтор с тем же ключом и теми же данными возвращает **ту же** заявку (201 + заголовок
  `Idempotent-Replayed: true`), событий в `request_events` не добавляется.
- Тот же ключ с другими данными — 422 `idempotency_key_reused`.
- Ключ хранится в самой заявке (`requests.idempotency_key`, миграция 0005) под частичным
  уникальным индексом `(hotel_id, guest_session_id, idempotency_key)`. Отдельного хранилища нет:
  ответ и так собирается из заявки, а Redis для этого пришлось бы делать durable.
- Параллельные дубли сериализует `SELECT ... FOR UPDATE` на строке гостевой сессии; уникальный
  индекс — страховка на случай гонки в обход этого пути.

### Статусы

```
new ──► accepted ──► in_progress ──► done      персонал может прыгать вперёд:
 │  └──────────────┴─────────────────▲         полотенца несут сразу, без «принято»
 └──► cancelled ◄── accepted, in_progress      (персонал)
      cancelled ◄── new, accepted              (гость — пока не взяли в работу)
```

- `done` и `cancelled` — конечные: переоткрыть нельзя, 409 `invalid_transition` с деталями
  `{from, to, allowed}`.
- Переход в текущий же статус — **не ошибка, а no-op**: двойной клик и ретрай после таймаута
  ничего не меняют и не пишут событие.
- Таблицы переходов раздельные: гостю доступно подмножество переходов персонала, и проверяется
  оно на сервере, а не в интерфейсе.
- Строка заявки берётся `FOR UPDATE`: два сотрудника, нажавшие «Принять» одновременно, не создадут
  двух событий. Исполнителем остаётся тот, кто взял заявку первым.
- Каждая смена статуса — строка в `request_events` (append-only): кто, когда, из чего, во что,
  с комментарием. Это лента истории для гостя и след для разбора для отеля.

### Лимиты

| | |
|---|---|
| Скан QR | 30/мин на IP (гости отеля сидят за одним NAT) и 20/10 мин на сам токен |
| Гостевые ручки | 60/мин на сессию |
| Создание заявки | 10/10 мин на сессию — человек в номере не создаёт их пачками |

Заявки и сессии гостя не дают ни одной ручки персонала и наоборот: cookie не пересекаются,
guard'ы разные.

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
- **Аутентификация** (`test_auth_*.py`, тоже ролью `hotelos_app`, запросы через ASGI-приложение):
  - cookie и тенант в `/me`;
  - пять видов неудачного входа дают байт-в-байт одинаковый ответ и время в пределах ×1.5;
  - расписание задержек 0/1/2/4/8 по (аккаунт, IP); распределённая блокировка (3 IP — да, 2 — нет);
    строгая блокировка `hotel_admin` и её истечение; несуществующий email защищён так же, как
    reception; пересчёт устаревшего хеша;
  - logout / logout-all / деактивация / смена пароля;
  - idle- и absolute-TTL;
  - CSRF, включая чужой токен и подброшенную cookie;
  - все три rate limit;
  - роли: роль из БД, reception → 403 на `/admin`;
  - все GET-ручки персонала отеля A не содержат ни одного идентификатора отеля B;
  - сырого sid нет ни в Redis, ни в логах.
- **Админка** (`test_admin_*.py`):
  - разбор диапазонов, bulk-создание;
  - ротация и отзыв QR (старый токен перестаёт резолвиться, сессии гаснут);
  - PDF: число табличек и страниц, каждая ссылка из PDF резолвится в свой номер;
  - последний админ, разблокировка (включая окно распределённой атаки), сброс пароля;
  - услуги по отелям;
  - 404 на объекты чужого отеля;
  - reception получает 403 на **каждой** ручке `/admin/**`, включая будущие.
- **Гость и заявки** (`test_guest_flow.py`, `test_requests.py`):
  - скан QR (в том числе отозванный, чужой, неактивный отель), атрибуты cookies, повторный скан
    (продление без новой сессии), скан другого номера;
  - создание заявки: схема формы, `date-time` без зоны, размер payload, выключенная услуга;
  - idempotency: повтор, повтор с другими данными, пять параллельных дублей, нумерация;
  - гость видит только свои заявки (соседний номер и другой отель — 404), CSRF (включая
    подделку обеих половин double-submit), лимиты, отзыв QR гасит сессию;
  - state machine как таблица: разрешённые, запрещённые, no-op на том же статусе,
    гость ⊆ персонал;
  - персонал: ленты `open/closed/all`, след событий, назначение исполнителя, повтор статуса без
    события, 409 на переоткрытии, изоляция отелей;
  - сквозной сценарий: админ выпускает QR → гость сканирует, заказывает такси → ресепшен ведёт
    до `done` → гость видит историю, отменить уже поздно.
- **Резолверы**, **миграции** (модели = схема, имена CHECK-ограничений, `downgrade base` начисто),
  **seed**, **health**.

- **Печать и выезд** (`test_admin_rooms.py`, `test_core.py`): в Redis лежит шифротекст, а не
  токены; блоб из другого задания не читается; смена ключа делает задания недоступными;
  выключенное окно отвечает 409; чекаут гасит сессии номера, не трогая QR и соседние номера,
  и не выселяет второй телефон сам по себе.

**Проверка «от обратного»** — `make mutations`: скрипт ломает инвариант в коде и убеждается,
что тест краснеет (20 мутаций: фильтры «мои заявки», idempotency, state machine, CSRF гостя,
валидация payload, шифрование токенов печати, чекаут). Два предохранителя: целевые тесты
обязаны быть зелёными **до** мутации, а множество упавших — совпадать с объявленным. Иначе
«тест упал» легко перепутать с «тест поймал мутацию»: опечатка в пути к файлу даёт тот же
ненулевой код возврата, а задетый сосед — ложное чувство покрытия.

Redis в тестах — отдельная логическая БД 15, очищается перед каждым тестом. Задержки входа в
тестах записываются, а не выжидаются (фикстура `login_delays`).

Тесты с маркером `timing` (замер времени ответа) исключены из `make test` и блокирующей джобы:
на shared-раннере их шум выше порога. Запуск — `make test-timing`, в CI — отдельная джоба
`backend:timing` с `allow_failure`.

## Структура

```
backend/
  app/
    core/        config, tenancy (TenantContext), security (токены, HMAC, argon2id),
                 crypto (AES-GCM для значений в Redis), password_policy (+ denylist),
                 rate_limit, errors, logging, request_meta, ids
    db/          base (Base, миксины), session (engine, tenant_session, get_session),
                 resolvers, models (реестр моделей)
    modules/
      auth/      router, service (вход, смена пароля), sessions (Redis), dependencies
                 (get_current_staff, csrf_protect, require_roles, STAFF_GUARD), cookies, schemas
      rooms/     модель, service (диапазоны, выпуск/отзыв QR), plates (PDF), router
                 (/staff/rooms, /admin/rooms)
      staff/     модель, service (последний админ, временные пароли), schemas, /admin/staff
      catalog/   модели, справочник 5 услуг, /admin/services
      audit/     модель + record() / record_staff_action()
      guests/    модель, cookies, dependencies (get_current_guest, GUEST_GUARD),
                 router (/guest/sessions, /guest/me, /guest/services)
      requests/  модели, state (таблицы переходов), payload (JSON Schema), service,
                 router (/guest/requests, /staff/requests)
      hotels, telegram — модели
    cli/         db_bootstrap, seed
    api/v1/      health, router (сборка /auth, /guest, /staff, /admin)
  migrations/    0001 схема · 0002 RLS, гранты, резолверы · 0003 блокировка входа, audit ip_hash
                 · 0004 must_change_password · 0005 idempotency_key заявки
  scripts/       mutation_check.py — проверка «от обратного» (make mutations)
  tests/
frontend/
  app/[slug]/login   форма входа       app/[slug]/password  смена (в т.ч. обязательная) пароля
  app/[slug]/app     layout (сессия + навигация), главная, rooms/, services/, staff/ (hotel_admin)
  lib/api.ts         браузер: fetch + credentials + X-CSRF-Token
  lib/api-server.ts  Server Components: проброс cookie в API, requireStaff(slug, {admin})
```

## Дальше

- **Phase 6 — гостевое приложение:** `/g/{token}` → меню услуг → форма, отрисованная по
  `form_schema` (рендер общий, не по компоненту на услугу) → экран статуса с SSE; i18n en/ru/uz.
- **Phase 7 — дашборд ресепшена** (лента заявок, карточка номера с кнопкой выезда) **и
  Telegram-бот.**

