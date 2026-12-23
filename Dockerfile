# Backend image, used by the sandbox and by deployments.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

# uv installs the locked dependencies quickly and reproducibly.
COPY --from=ghcr.io/astral-sh/uv:0.9.1 /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies first so this layer is cached until the lock file changes.
# The README is listed in pyproject.toml, so it must be present.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY manage.py ./
COPY src ./src
# The 3D room models. Mount another folder here (or set ROOM_MODELS_DIR) to add more.
COPY room-models ./room-models

# Run as an ordinary user, never as root.
RUN useradd --create-home app && chown -R app /app
USER app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/src" \
    DJANGO_SETTINGS_MODULE="venue_ticketing.settings.prod"

EXPOSE 8000
CMD ["gunicorn", "venue_ticketing.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3"]
