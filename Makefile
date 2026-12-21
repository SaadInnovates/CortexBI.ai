.PHONY: install up down lint format typecheck test test-legacy snapshots check

install:            ## Install Python workspace + git hooks
	uv sync
	uv run pre-commit install

up:                 ## Start backing services
	docker compose -f infra/docker-compose.yml up -d --wait

down:
	docker compose -f infra/docker-compose.yml down

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy packages tests

test:               ## Core + characterization tests with coverage
	uv run pytest packages tests --cov --cov-report=term-missing

test-legacy:
	uv run pytest legacy/tests

snapshots:          ## Regenerate characterization snapshots (intentional changes only)
	CORTEXBI_UPDATE_SNAPSHOTS=1 uv run pytest tests/characterization

check: lint typecheck test test-legacy
