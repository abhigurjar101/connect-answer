.PHONY: bootstrap dev test lint migrate export-openapi gen-client

bootstrap:
	uv sync --all-packages --group dev
	pnpm install
	pnpm --filter @connect/shared-ui build:tokens

dev:
	docker compose up -d
	uv run --directory backend alembic upgrade head
	uv run connect-api

test:
	uv run pytest

lint:
	uv run ruff check backend scripts
	uv run ruff format --check backend scripts
	uv run pyright
	pnpm lint
	pnpm typecheck

migrate:
	uv run --directory backend alembic upgrade head

export-openapi:
	uv run python scripts/build/export_openapi.py

gen-client:
	pnpm --filter @connect/api-client generate
