# One command for each everyday task. Run `make help` to list them.
# Commands run through uv, so the right virtual environment is always used.
.DEFAULT_GOAL := help
RUN := uv run

.PHONY: help hooks lint format typecheck test test-all check run migrate up down logs frontend-check

help: ## Show this list
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

hooks: ## Install the pre-commit hooks
	$(RUN) pre-commit install

lint: ## Lint and check formatting (ruff)
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format: ## Fix lint problems and format the code
	$(RUN) ruff check . --fix
	$(RUN) ruff format .

typecheck: ## Type check (mypy)
	$(RUN) mypy src tests

test: ## Unit tests that need no database service
	$(RUN) pytest -m "not postgres"

test-all: ## All unit tests (needs PostgreSQL running)
	$(RUN) pytest

check: lint typecheck test ## The phase gate for the backend

run: ## Run the Django development server
	$(RUN) python manage.py runserver

migrate: ## Apply database migrations
	$(RUN) python manage.py migrate

up: ## Start the container sandbox
	docker compose up --build -d

down: ## Stop the container sandbox
	docker compose down

logs: ## Follow the sandbox logs
	docker compose logs -f

frontend-check: ## Frontend lint, unit tests and build
	cd frontend && npm run lint && npm run test && npm run build
