# YouTube Visibility Engine

Workspace-scoped web app for monitoring public YouTube channels, generating ranked comment drafts, and explicitly publishing one confirmed comment per video and posting identity.

The SaaS delivery plan includes the offline legacy ownership migration and restore rehearsal. [Legacy workspace migration](SAAS_TASKS.md#legacy-ownership-migration-and-rehearsal)

## SaaS account setup

The FastAPI backend owns app sign-in and password recovery. The legacy admin can still sign in with a username. New accounts use verified email and choose their password when they redeem the verification link. Google sign-in is available for app access. Existing users must sign in first and link their Google account in Settings. Google OAuth for YouTube publishing is a separate connection. Google-only users can use password recovery to set a password for password-confirmed account actions.

Configure a transactional SMTP relay with STARTTLS using the `SMTP_*` variables in `.env.example`. Email links use `PUBLIC_BASE_URL`. Keep `REGISTRATION_ENABLED=false` in production until release acceptance. Test signup and recovery on a disposable deployment with `REGISTRATION_ENABLED=true`. Start at `/register`. After verification and sign-in, open **Workspace setup** to follow your first channel and continue to the approval queue. The migrated admin can add a verified address from **Settings**.

In **Settings → YouTube Publishing Account**, connect Google and choose the YouTube channel shown after consent. Credentials are encrypted and linked to that workspace. Publishing starts disabled, and optional **Auto-comment on new videos** and **Auto-like new videos** controls default to disabled (running only while Google OAuth is connected and Publishing is enabled). Enable Publishing in Settings, then open **Publish** on an approved draft to confirm the exact text, destination video and posting channel. Reconnecting replaces the local credentials and clears pending confirmations. Disconnecting removes local credentials and requests revocation from Google. Replacement leaves the previous Google grant in place because Google revocation can invalidate other tokens for that same grant. [Google token revocation](https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke)

Transcript context is off by default. In the superadmin panel, enable it for individual workspaces or enable it globally for every user. When enabled, draft generation fetches a public video transcript from Heuristica when available and sends a bounded excerpt with video metadata to the configured language model. The generated topic and key points summarize the available source. Transcript fetch failures fall back to metadata; transcripts are not stored. `TRANSCRIPT_FETCH_ENABLED` sets the global default when no superadmin setting has been saved.


## Connect Telegram

Use a dedicated bot created through BotFather. Open **Settings → Telegram alerts**, enter the bot token, and generate a pairing code. Send the command in a private chat with the bot, then check and confirm the detected destination in Settings. The code expires after ten minutes. Once connected, send a test alert and set preferences for draft-ready and reply alerts. Replacing a bot token requires pairing the chat again.

Draft alerts can include **Approve**, **Reject** and a link to the web review queue. Review buttons expire after two days. Tapping **Approve** in Telegram saves approval and automatically schedules publishing using your workspace delay when Google OAuth is connected and publishing is enabled (otherwise leaving the draft approved for web confirmation). Bots connected before Telegram review was added can deliver alerts with a queue link. Reconnect and pair the bot in Settings to enable review buttons.

Telegram must be able to reach `PUBLIC_BASE_URL` over HTTPS. The app registers a workspace-specific webhook and encrypts the bot token with `TOKEN_ENCRYPTION_KEY`. [Telegram Bot API webhooks](https://core.telegram.org/bots/api#setwebhook)

## Workspace & operator limits

- `MAX_ACTIVE_ACCOUNTS` (default `50`) and `MAX_MONITORED_CHANNELS` (default `200`, excluding already-monitored shared channels) bound registration and WebSub leases on the 1 GB target VM.
- `WORKSPACE_FOLLOW_LIMIT` defaults to 20 active channels per workspace. `WORKSPACE_DAILY_GENERATION_LIMIT` defaults to 30 attempts per workspace (and `GLOBAL_DAILY_GENERATION_LIMIT` defaults to 250 service-wide), resetting at midnight in Asia/Kolkata. Initial generation, retries and manual regeneration each use one attempt. An automatic replacement batch is part of its initial attempt.
- `DAILY_PUBLISH_LIMIT` defaults to 20 posts/reservations per posting channel per Asia/Kolkata day (`GLOBAL_DAILY_PUBLISH_LIMIT` defaults to 100 service-wide).

`VIDEO_METADATA_BATCH_SIZE` and `VIDEO_GENERATION_BATCH_SIZE` default to 10 and 2 per worker pass. Draft jobs run one at a time, starting with the workspace served least recently. The Channels page shows when upload metadata is due for a retry. The Videos page shows when draft processing is due to retry or resume after the daily limit.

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

Edit `.env` for local development (`PUBLIC_BASE_URL=http://localhost:8000`, `DATABASE_URL=postgresql+psycopg://amarjeet@localhost:5432/youtube_visibility_engine`, a random `JWT_SECRET`, `ADMIN_PASSWORD`, `YOUTUBE_API_KEY`, `GEMINI_API_KEY` (primary), and `NEBIUS_API_KEY` (fallback when Gemini tokens are exhausted)).

Generate a `TOKEN_ENCRYPTION_KEY` for optional YouTube OAuth publishing:

```bash
cd backend
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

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

### 4. Verify Nebius model ID

```bash
cd backend
uv run python -c '
import os, json, httpx
from dotenv import load_dotenv
load_dotenv("../.env")
r = httpx.post(
    f"{os.environ.get(\"NEBIUS_BASE_URL\", \"https://api.tokenfactory.nebius.com/v1\")}/chat/completions",
    headers={"Authorization": f"Bearer {os.environ[\"NEBIUS_API_KEY\"]}"},
    json={
        "model": os.environ.get("NEBIUS_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash-1017"),
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "Return JSON with context and comments."},
            {"role": "user", "content": json.dumps({"title": "Balcony Herbs", "category": "Gardening", "description": "Growing basil and mint in limited morning sun."})},
        ],
    },
    timeout=30.0,
)
print(r.status_code, r.json()["choices"][0]["message"]["content"][:200])
'
```

### 5. Start the API and run checks

```bash
cd backend
uv run uvicorn app.main:app --reload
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

The static export is generated in `frontend/out` and served over HTTPS by Nginx in production.

The frontend can be installed from a supported browser's install menu or added to the home screen on iOS. Installation and the offline fallback require HTTPS (localhost also qualifies); the service worker is registered in production builds. Workspace data and actions require a connection and are not cached for offline use.

---

## Oracle Cloud 1 GB VM Deployment

### 1. DNS & TLS
1. Point an `A` record for `your-domain.example` to the Oracle Cloud VM's public IPv4 address.
2. Open ingress ports `80` and `443` in the Oracle VCN security list and VM firewall (`ufw`/`iptables`).
3. Obtain a Let's Encrypt certificate before starting Nginx (or using `--standalone` on port 80):
   ```bash
   sudo certbot certonly --standalone -d your-domain.example
   ```
   Set `TLS_CERTS_DIR=/etc/letsencrypt/live/your-domain.example` and `PUBLIC_BASE_URL=https://your-domain.example` in `.env`.

### 2. Google API & Both Callbacks
1. In Google Cloud Console, enable **YouTube Data API v3** and create `YOUTUBE_API_KEY`.
2. Configure the OAuth consent screen (`https://www.googleapis.com/auth/youtube.force-ssl`) and create a **Web application** OAuth client (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).
3. Register the OAuth callback URI:
   - `https://your-domain.example/api/oauth/youtube/callback`
   - `https://your-domain.example/api/auth/google/callback` (Google sign-in; requests only OpenID and email)
4. WebSub notifications use the public callback:
   - `https://your-domain.example/webhook`

### 3. Pull CI Images, Migrate, Bootstrap Admin, and Start Compose
GitHub Actions packages the checked static export and backend in parallel after checks pass. On an amd64 VM, set `BACKEND_IMAGE=ghcr.io/<owner>/<repo>-backend:<commit-sha>` and `FRONTEND_IMAGE=ghcr.io/<owner>/<repo>-nginx:<commit-sha>` in `.env`, using lowercase package names and the same full SHA from a successful `main` run. Sign in with `docker login ghcr.io` for private packages. For first-time setup, run:

```bash
set -e
docker compose pull
docker compose up -d --wait --pull never db
docker compose run --rm --no-deps --pull never backend uv run --no-sync alembic upgrade head
docker compose run --rm --no-deps --pull never backend uv run --no-sync python -m app.setup_admin
docker compose up -d --no-build --pull never
```

Verify all three services (`db`, `backend`, `nginx`) are healthy and `https://your-domain.example/api/health` returns `{"status":"ok"}`.

For subsequent releases, pull the new images before pausing the backend for migrations. See the [deployment guide](DEPLOYMENT.md#7-deploying-updates).

### 4. Database Backup, Restore, Rollback & Incident Recovery

**Backup:**
```bash
docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > backup_$(date +%F).sql
```

Restore into a new database with the backend stopped and reconcile YouTube sends before resuming dispatch. See [DEPLOYMENT.md](DEPLOYMENT.md) for full installation, upgrade, OAuth/SMTP/Telegram setup, secrets rotation, rollback, and incident recovery procedures. Keep `REGISTRATION_ENABLED=false` until all S6.3 release acceptance checks are recorded.
