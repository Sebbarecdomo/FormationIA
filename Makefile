COMPOSE = docker compose -f .docker/docker-compose.yml

.PHONY: help install db-up db-down db-status migration migrate bronze bronze-check report notebook

help:
	@echo Cibles : install, db-up, db-down, db-status, migration m="...", migrate, bronze, bronze-check, report, notebook

install:
	uv sync

db-up:
	$(COMPOSE) up -d

db-down:
	$(COMPOSE) down

db-status:
	$(COMPOSE) ps

migration:
ifndef m
	$(error Usage : make migration m="description")
endif
	uv run --env-file .env alembic revision --autogenerate -m "$(m)"

migrate:
	uv run --env-file .env alembic upgrade head

bronze:
	uv run --env-file .env python -m bronze.ingest

bronze-check:
	uv run --env-file .env python -m bronze.ingest --check

report:
	uv run --env-file .env python -m bronze.report

notebook:
	uv run --env-file .env jupyter lab