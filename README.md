# HotelOS — Phase 1 (скелет)

Digital Concierge для гостиниц. Этот коммит — только каркас: FastAPI + Next.js + PostgreSQL + Redis
в Docker Compose, с честными healthcheck'ами. Бизнес-логики пока нет.

## Запуск

```bash
cp .env.example .env
make init          # или: docker compose build && docker compose up -d
```

Первая сборка — 2–4 минуты (образы + npm install).

| Сервис | URL |
|---|---|
| Web (Next.js) | http://localhost:3000 |
| API (Swagger) | http://localhost:8000/docs |
| Liveness | http://localhost:8000/api/v1/healthz |
| Readiness | http://localhost:8000/api/v1/readyz |
| Metrics | http://localhost:8000/metrics |
| PostgreSQL | localhost:5432 (hotelos / hotelos_local_dev_only) |
| Redis | localhost:6379 |

На главной странице `web` — статус API, PostgreSQL и Redis. Все три зелёные = окружение поднялось.

## Проверка

```bash
make health        # healthz + readyz
make test          # pytest
make lint          # ruff + tsc
make logs-api
```

## Что уже правильно заложено

- **`/healthz` vs `/readyz`** — liveness не трогает внешние зависимости (иначе рестарт-петля),
  readiness проверяет PG и Redis и отдаёт 503, если они недоступны. Готово к k8s без переписывания.
- **Вся конфигурация из env** (12-factor), ноль значений в коде.
- **Graceful shutdown** — пул БД и Redis закрываются в `lifespan`.
- **Порты БД и Redis слушают только 127.0.0.1**, наружу не торчат.
- **Alembic подключён**, но миграций ещё нет — это Phase 2.
- **Модульная структура** `app/modules/*` — под неё уже есть место, монолит не превратится в кашу.
- **Хот-релоад** и бэкенда (uvicorn --reload), и фронта — код смонтирован volume'ом.

## Структура

```
backend/
  app/
    main.py            FastAPI, CORS, metrics, lifespan
    core/config.py     Settings (pydantic-settings)
    db/session.py      async engine + sessionmaker  → сюда придёт RLS
    db/redis.py        redis client
    api/v1/health.py   healthz / readyz
    api/v1/router.py   сборка роутеров v1
  migrations/          alembic (пусто до Phase 2)
  tests/
frontend/
  app/page.tsx         статус-страница
  lib/api.ts           клиент API
docker-compose.yml
Makefile
```

## Известные заглушки

- `readyz` проверяет БД, но таблиц ещё нет — это нормально.
- Nginx/Caddy в локальном окружении нет: web и api открыты напрямую. Reverse proxy добавим
  в Phase 12 вместе с TLS.
- Prometheus/Grafana/Loki не подняты локально — они не нужны для разработки, только в проде.

## Дальше

**Phase 2 — база данных:** SQLAlchemy-модели, первая миграция, PostgreSQL RLS,
тест изоляции тенантов, seed с демо-отелем и номерами.
