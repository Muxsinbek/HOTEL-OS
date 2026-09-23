.DEFAULT_GOAL := help
COMPOSE := docker compose
PLAYWRIGHT_IMAGE := mcr.microsoft.com/playwright:v1.49.1-noble
API := $(COMPOSE) exec api

help: ## Показать команды
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

init: ## Первый запуск: .env → сборка → старт → роли БД → миграции → seed
	@test -f .env || cp .env.example .env
	$(COMPOSE) build
	$(COMPOSE) up -d --wait
	$(MAKE) db-bootstrap migrate seed
	@echo "\n  web  → http://localhost:3000\n  api  → http://localhost:8000/docs\n"

up: ## Поднять всё
	$(COMPOSE) up -d

down: ## Остановить
	$(COMPOSE) down

clean: ## Остановить и удалить данные (!)
	$(COMPOSE) down -v

logs: ## Логи всех сервисов
	$(COMPOSE) logs -f --tail=100

logs-api: ## Логи API
	$(COMPOSE) logs -f --tail=100 api

ps: ## Статус контейнеров
	$(COMPOSE) ps

sh-api: ## Shell внутри api
	$(API) bash

# ── База данных ─────────────────────────────────────────────────

db-bootstrap: ## Роли PostgreSQL и права на БД (идемпотентно, суперпользователь)
	$(API) python -m app.cli.db_bootstrap

migrate: ## Применить миграции (роль hotelos_migrator)
	$(API) alembic upgrade head

downgrade: ## Откатить последнюю миграцию
	$(API) alembic downgrade -1

revision: ## Новая миграция по моделям: make revision m="add rooms"
	$(API) alembic revision --autogenerate -m "$(m)"

seed: ## Справочник услуг + демо-отель (идемпотентно)
	$(API) python -m app.cli.seed

seed-reset: ## Пересоздать демо-отель (новые QR-токены)
	$(API) python -m app.cli.seed --reset

db-reset: ## Снести БД и поднять заново: bootstrap → migrate → seed (!)
	$(API) python -m app.cli.db_bootstrap --recreate
	$(MAKE) migrate seed

psql: ## psql суперпользователем (видит всё, RLS не действует)
	$(COMPOSE) exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

psql-app: ## psql ролью hotelos_app (как API: под RLS)
	$(COMPOSE) exec postgres sh -c 'psql -U hotelos_app -d "$$POSTGRES_DB"'

# ── Качество ────────────────────────────────────────────────────

test: ## Тесты бэкенда (отдельная БД hotelos_test, пересоздаётся)
	$(API) pytest -q

test-timing: ## Тесты с замерами времени (в CI — неблокирующая джоба)
	$(API) pytest -q -m timing

mutations: ## Проверка «от обратного»: ломаем инвариант → тест обязан упасть
	$(API) python scripts/mutation_check.py

test-web: ## Юнит-тесты фронта (рендерер формы по form_schema)
	$(COMPOSE) exec web npm test

E2E_COMPOSE := docker compose -f docker-compose.yml -f docker-compose.e2e.yml
E2E_RUN := docker run --rm --network hotelos_default -e WEB_URL=http://web-e2e:3000 -v "$(CURDIR)/e2e:/work" -w /work $(PLAYWRIGHT_IMAGE)

e2e: ## Playwright: гостевой сценарий в браузере (поднимает фронт в prod-сборке)
	$(E2E_COMPOSE) up -d --build web-e2e
	$(E2E_RUN) sh -c "npm install --silent --no-audit --no-fund && npx playwright test"

perf: ## Бюджет первого экрана гостя на 3G Slow
	$(E2E_COMPOSE) up -d --build web-e2e
	$(E2E_RUN) sh -c "npm install --silent --no-audit --no-fund && node perf.mjs"

lint: ## Линтеры
	$(API) ruff check app tests migrations
	$(COMPOSE) exec web npm run typecheck

health: ## Проверить готовность
	@curl -fsS http://localhost:8000/api/v1/healthz | python3 -m json.tool
	@curl -sS  http://localhost:8000/api/v1/readyz  | python3 -m json.tool

.PHONY: help init up down clean logs logs-api ps sh-api db-bootstrap migrate downgrade \
	revision seed seed-reset db-reset psql psql-app test test-timing mutations test-web e2e perf lint health
