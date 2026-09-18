.DEFAULT_GOAL := help
COMPOSE := docker compose

help: ## Показать команды
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

init: ## Первый запуск: .env + сборка + старт
	@test -f .env || cp .env.example .env
	$(COMPOSE) build
	$(COMPOSE) up -d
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
	$(COMPOSE) exec api bash

psql: ## psql в базу
	$(COMPOSE) exec postgres psql -U hotelos -d hotelos

test: ## Тесты бэкенда
	$(COMPOSE) exec api pytest -q

lint: ## Линтеры
	$(COMPOSE) exec api ruff check app tests
	$(COMPOSE) exec web npm run typecheck

migrate: ## Применить миграции
	$(COMPOSE) exec api alembic upgrade head

revision: ## Новая миграция: make revision m="add rooms"
	$(COMPOSE) exec api alembic revision -m "$(m)"

health: ## Проверить готовность
	@curl -fsS http://localhost:8000/api/v1/healthz | python3 -m json.tool
	@curl -sS  http://localhost:8000/api/v1/readyz  | python3 -m json.tool

.PHONY: help init up down clean logs logs-api ps sh-api psql test lint migrate revision health
