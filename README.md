# Venue Ticketing System

Multi-tenant ticketing platform. This repository holds the backend core (Django, Django REST
Framework, Celery, PostgreSQL) and the web frontend in `frontend/`.

## Getting started

Requirements: [uv](https://docs.astral.sh/uv/), Node 22 or newer, PostgreSQL 16, and Docker (only
for the container sandbox).

One-time database setup (run in `psql` as the `postgres` user, choosing your own password):

```sql
CREATE ROLE venue LOGIN PASSWORD 'choose-a-password' CREATEDB;
CREATE DATABASE venue_ticketing OWNER venue;
```

`CREATEDB` lets the test runner create its own temporary test database.

```bash
cp .env.example .env          # then edit the values
source sourceme.sh            # creates .venv, installs everything, loads .env
                              # (run it twice on a brand new clone: the first run only creates .venv)
make hooks                    # install the pre-commit hooks
```

### Everyday commands

| Command | What it does |
|---|---|
| `make lint` | ruff lint and format check |
| `make format` | apply ruff fixes and formatting |
| `make typecheck` | mypy |
| `make test` | unit tests that need no database service |
| `make test-all` | all unit tests, needs PostgreSQL running |
| `make check` | lint, typecheck and test: the phase gate |
| `make up` / `make down` | start / stop the container sandbox (PostgreSQL, Redis, backend, worker, frontend) |
| `make frontend-check` | frontend lint, tests and build |

## Layout

```
src/venue_ticketing/   backend package (settings, urls, celery, one folder per app)
tests/                 unit tests
frontend/              React + TypeScript web app
docker-compose.yml     local sandbox
docs/                  planning documents
```

## Working rules

- Conventional commits: `feat:`, `fix:`, `chore:`, `docs:`, `refactor:`.
- Small, focused pull requests.
- Every phase must pass `make check` and `make frontend-check` before the next one starts.
- Secrets live in `.env` only. `.env` is ignored by git; `.env.example` lists what is needed.
