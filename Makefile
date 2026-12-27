.PHONY: install up down lint format typecheck test check migrate api worker evals evals-live evals-team mcp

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
	uv run mypy packages apps/api/src tests

test:               ## Core, characterization and API tests (API needs `make up`)
	uv run pytest packages tests apps/api/tests --cov --cov-report=term-missing

migrate:            ## Apply database migrations (as the schema owner)
	cd apps/api && uv run alembic upgrade head

api:                ## Run the API with reload
	uv run uvicorn cortexbi_api.main:app --reload --port 8000

worker:             ## Run the background worker (Linux/macOS; arq needs POSIX signals)
	uv run arq cortexbi_api.jobs.WorkerSettings

check: lint typecheck test

evals:              ## Validate the eval harness offline (free)
	uv run python -m cortexbi_core.evals --provider oracle $(ARGS)

evals-live:         ## Run the golden questions against Groq (uses API credits)
	uv run python -m cortexbi_core.evals --provider groq $(ARGS)

evals-team:         ## Run the golden questions against Groq with the multi-agent team (uses API credits)
	uv run python -m cortexbi_core.evals --provider groq --mode team $(ARGS)

mcp:                ## Serve the shared analysis tools over MCP (stdio) for a local file: make mcp DATA=sales.csv
	uv run cortexbi-mcp --data $(DATA) --analyze
