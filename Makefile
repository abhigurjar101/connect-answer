.PHONY: bootstrap dev test lint migrate export-openapi gen-client

bootstrap:
	uv sync --all-packages --group dev
	pnpm install
	pnpm --filter @connect/design-tokens build

dev:
	docker compose up -d
	$(MAKE) migrate
	uv run connect-api

test:
	uv run pytest

lint:
	uv run ruff check backend scripts
	uv run ruff format --check backend scripts
	uv run pyright
	uv run lint-imports
	pnpm lint
	pnpm typecheck

# Three lines, in order (database/README.md). Never on host start.
migrate:
	uv run connect-migrate control-plane
	uv run connect-migrate platform
	uv run connect-migrate fleet

export-openapi:
	uv run python scripts/build/export_openapi.py

gen-client:
	pnpm generate
