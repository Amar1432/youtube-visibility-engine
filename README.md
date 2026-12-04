# YouTube Visibility Engine

Private admin tool for monitoring public YouTube channels, generating ranked comment drafts, and explicitly publishing one confirmed comment per video.

## Local Backend Setup

### Prerequisites

- Python 3.12+ and [`uv`](https://docs.astral.sh/uv/)
- PostgreSQL running locally

### 1. Create databases and configure environment

```bash
createdb youtube_visibility_engine
createdb youtube_visibility_engine_test
cp .env.example .env
```

Edit `.env` with your local `DATABASE_URL`, a random `JWT_SECRET` (at least 16 characters), `ADMIN_PASSWORD`, `YOUTUBE_API_KEY` (required for live channel validation and video metadata lookups), and `NEBIUS_API_KEY` / `NEBIUS_MODEL` (default `deepseek-ai/DeepSeek-V4.1-Flash-1017` for draft generation). For live WebSub hub callbacks, `PUBLIC_BASE_URL` must be a publicly reachable HTTPS URL exposing `/webhook`.

### 2. Install dependencies and run migrations

```bash
cd backend
uv sync
uv run alembic upgrade head
```

### 3. Bootstrap the single admin user

```bash
cd backend
PYTHONPATH=. uv run python -m app.setup_admin
```

Running this command again is safe and will not create a second admin user.

### 4. Start the API

```bash
cd backend
uv run uvicorn app.main:app --reload
```

Verify health at `http://localhost:8000/api/health`.

### 5. Run tests and linting

```bash
cd backend
PYTHONPATH=. uv run pytest -v
uv run ruff check app tests
```

## Frontend Setup

```bash
cd frontend
bun install
bun run lint
bun run build
```

The static export is generated in `frontend/out` and assumes same-origin `/api` proxying in production (or `NEXT_PUBLIC_API_BASE_URL` during local development).
