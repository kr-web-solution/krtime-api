# krtime-api

KRTime backend — FastAPI, async SQLAlchemy, Valkey, Alembic.

## Setup

```bash
cp .env.example .env
# edit .env with real secrets — never commit .env / .env.production
py -3.12 -m venv .venv
.venv\Scripts\activate   # Windows
pip install -r requirements-dev.txt
uvicorn app.main:app --host %API_HOST% --port %API_PORT%
```

## Docker

```bash
# Compose reads secrets from .env in this repo
docker compose -f infra/docker/compose.dev.yml --env-file .env up --build
```

## Tests

```bash
pytest
ruff check app tests
```
