# Deploying on Vercel

`vercel.json` runs three parts from this repository, all on one domain:

| Part | Image | What it does |
| --- | --- | --- |
| `frontend` | `frontend/Dockerfile` | Staff dashboard and buyer site |
| `backend` | `Dockerfile` | The API (`/api`, `/health`, `/metrics`) |
| `worker` | `Dockerfile` | Celery worker and scheduler: emails, expiring holds, reports |

Container images, Services and Daemons were all in beta when this was written. The same two
Dockerfiles work on any other container host, where the worker is the backend image started with
the command in `vercel.json`.

## Before you start

- **Plan.** The worker runs all the time, which is more than the free Hobby plan allows, and
  Hobby is for non-commercial use. Use Pro.
- **Database.** A hosted PostgreSQL 16 database.
- **Redis.** A hosted Redis reached over TCP. For a `rediss://` address add
  `?ssl_cert_reqs=required` to the end. Celery asks Redis for work continually, so prefer a
  fixed monthly price over paying per command.
- Put the database, Redis and the worker in the same region (`sin1` in `vercel.json`).

## Environment variables

Set these in the Vercel project. Generate secrets as shown in `.env.example`, and use new ones,
never your development values.

| Name | Value |
| --- | --- |
| `PORT` | `8000` |
| `DJANGO_SECRET_KEY` | secret |
| `TOTP_ENCRYPTION_KEY` | secret (Fernet key) |
| `TICKET_SIGNING_KEY` | secret |
| `DJANGO_ALLOWED_HOSTS` | your domain, for example `tickets.example.com` |
| `CSRF_TRUSTED_ORIGINS` | `https://` followed by your domain |
| `DATABASE_URL` | from the database provider |
| `REDIS_URL` | from the Redis provider |
| `PUBLIC_BASE_URL`, `ADMIN_BASE_URL` | `https://` followed by your domain |
| `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | your mail server |

## First deployment

1. Import the repository in Vercel and add the variables above.
2. Create the tables from your own computer, with `DATABASE_URL` set to the hosted database.
   Do this again after any release that adds a migration.

   ```
   uv run python manage.py migrate
   uv run python manage.py create_owner --email you@example.com
   ```

3. Deploy, then open `/health/ready` and `/site`.

## Limits to know

- **Payments do not work yet.** The only provider is the fake one for development, and its pay
  page is switched off when `DEBUG` is off. A real provider is needed before selling.
- A response can be at most 4.5 MB, so keep each room model (`model.glb`) well under that.
- Room models are built into the image: adding one needs a new deployment.
- After five minutes without visitors the containers stop, so the next visit is slower.
