# Deployment Guide

This guide covers deploying **YouTube Visibility Engine** on a 1 GB RAM Ubuntu VM using Docker Compose (`db`, `backend`, `nginx`) and Let's Encrypt TLS.

> **Security note:** Never commit `.env`, TLS private keys, OAuth client secrets, API keys, or bot tokens to source control. Use placeholders in examples and keep `.env` only on the target host.

---

## 1. Prerequisites

- Ubuntu 22.04 / 24.04 VM (1 GB+ RAM) with SSH access
- A domain name with an `A` record pointing to the VM's public IPv4 address (`your-domain.example`)
- Accounts / credentials for:
  - Google Cloud Console (YouTube Data API v3 key + optional OAuth 2.0 Web Client)
  - Nebius Token Factory (`NEBIUS_API_KEY`)
  - Transactional SMTP email relay (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`)
  - Optional per-workspace Telegram bots paired through **Settings → Telegram alerts**

---

## 2. VM Bootstrap (1 GB RAM)

### 2.1 Optional 2 GB Swap for On-VM Source Builds

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

### 2.2 Install Docker Engine & Compose Plugin

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker "$USER"
```

Log out and back in so the `docker` group takes effect.

### 2.3 Firewall & Cloud Security Rules

1. Open inbound TCP ports **80** and **443** in your cloud provider's security list / firewall.
2. On the VM itself (for example, Oracle Ubuntu images with a default `REJECT` rule in `iptables`), allow ports `80` and `443` before any catch-all reject rule, and persist them:

```bash
sudo iptables -I INPUT 5 -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 5 -p tcp --dport 443 -j ACCEPT
sudo apt-get install -y iptables-persistent
sudo netfilter-persistent save
```

*(If using `ufw` instead: `sudo ufw allow 80/tcp && sudo ufw allow 443/tcp`.)*

---

## 3. TLS Certificate (Let's Encrypt)

Install Certbot and issue a certificate before starting `nginx` (port 80 must be free during `--standalone`):

```bash
sudo apt-get install -y certbot
sudo certbot certonly --standalone -d your-domain.example
```

Copy or mount the certificates into `./deploy/certs` (or point `TLS_CERTS_DIR` in `.env` to the directory containing `fullchain.pem` and `privkey.pem`):

```bash
mkdir -p ~/youtube-visibility-engine/deploy/certs
sudo cp /etc/letsencrypt/live/your-domain.example/fullchain.pem ~/youtube-visibility-engine/deploy/certs/
sudo cp /etc/letsencrypt/live/your-domain.example/privkey.pem ~/youtube-visibility-engine/deploy/certs/
sudo chown -R "$USER:$USER" ~/youtube-visibility-engine/deploy/certs
chmod 600 ~/youtube-visibility-engine/deploy/certs/privkey.pem
```

> When renewing certificates (`sudo certbot renew`), copy the updated `fullchain.pem` and `privkey.pem` into `deploy/certs/` and reload `nginx`: `docker compose restart nginx`.

---

## 4. Environment Configuration

Clone or sync the repository to `~/youtube-visibility-engine` on the VM, then create `.env` from `.env.example`:

```bash
cd ~/youtube-visibility-engine
cp .env.example .env
```

Generate strong random secrets locally or on the VM:

```bash
# JWT_SECRET (32+ chars) and TELEGRAM_WEBHOOK_SECRET
openssl rand -hex 32

# TOKEN_ENCRYPTION_KEY (Fernet key)
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Fill in `.env` with placeholders replaced by your real values:

- `PUBLIC_BASE_URL=https://your-domain.example`
- `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`
- `DATABASE_URL=postgresql+psycopg://<POSTGRES_USER>:<POSTGRES_PASSWORD>@db:5432/<POSTGRES_DB>`
- `JWT_SECRET`, `TOKEN_ENCRYPTION_KEY`
- `ADMIN_USERNAME=admin`, `ADMIN_PASSWORD=<strong-password>`
- `YOUTUBE_API_KEY=<google-api-key>`
- `NEBIUS_API_KEY=<nebius-api-key>`, `NEBIUS_MODEL=deepseek-ai/DeepSeek-V4.1-Flash-1017`
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` (required for Google sign-in and optional YouTube publishing)
- `SMTP_HOST`, `SMTP_PORT=587`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` (STARTTLS relay for email verification and password recovery)
- `SUPPORT_CONTACT` (email address or URL shown on `/privacy` before opening signup)
- `TLS_CERTS_DIR=./deploy/certs`
- Calibrated 1 GB VM and provider budget limits (defaults in `.env.example`):
  - `REGISTRATION_ENABLED=false` (keep closed until S6.3 release acceptance)
  - `MAX_ACTIVE_ACCOUNTS=50`, `MAX_MONITORED_CHANNELS=200`, `WORKSPACE_FOLLOW_LIMIT=20`
  - `WORKSPACE_DAILY_GENERATION_LIMIT=30`, `GLOBAL_DAILY_GENERATION_LIMIT=250`
  - `DAILY_PUBLISH_LIMIT=20`, `GLOBAL_DAILY_PUBLISH_LIMIT=100` (5,000 YouTube quota units/day max for `commentThreads.insert`)
  - `VIDEO_METADATA_BATCH_SIZE=10`, `VIDEO_GENERATION_BATCH_SIZE=2`, `VIDEO_WORKER_INTERVAL_SECONDS=10`
  - `CLOSED_ACCOUNT_RETENTION_DAYS=30`
- Leave legacy `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `TELEGRAM_WEBHOOK_SECRET` empty for SaaS deployments.

---

## 5. External Integrations Setup

### 5.1 Google Cloud Console (YouTube API & OAuth)

1. Enable **YouTube Data API v3** and create an API key (`YOUTUBE_API_KEY`).
2. Configure the **OAuth consent screen**:
   - Add scope `https://www.googleapis.com/auth/youtube.force-ssl`.
   - Add your support email (`SUPPORT_CONTACT`), privacy policy link (`https://your-domain.example/privacy`), and app homepage.
   - While in **Testing** mode, add your Google/YouTube test account emails under **Test users**. Publish the consent screen to **In production** and complete any required Google verification before enabling `REGISTRATION_ENABLED=true`.
3. Create a **Web application** OAuth 2.0 Client (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).
4. Add authorized redirect URI:
   - `https://your-domain.example/api/oauth/youtube/callback`
   - `https://your-domain.example/api/auth/google/callback` (Google sign-in)
5. WebSub channel upload notifications use:
   - `https://your-domain.example/webhook`

### 5.2 Telegram Alerts (Optional)

Connect and pair each workspace bot in **Settings → Telegram alerts**. The app registers the webhook when you connect the bot. Draft review can happen in Telegram. Confirm every YouTube post in the signed-in web queue.

For an older private install, remove the legacy bot’s command menu with Telegram’s `deleteMyCommands`. Old buttons and commands only provide guidance until the legacy owner migrates. [Telegram Bot API command settings](https://core.telegram.org/bots/api#deletemycommands)

---

## 6. First-Time Start & Database Bootstrap

On an amd64 VM, use the images from a successful `main` CI run. In the VM's `.env`, set both image references to the same full commit SHA. Replace the placeholders with the lowercase GitHub owner and repository name and the release commit.

```dotenv
BACKEND_IMAGE=ghcr.io/<owner>/<repo>-backend:<commit-sha>
FRONTEND_IMAGE=ghcr.io/<owner>/<repo>-nginx:<commit-sha>
```

For private packages, sign in to GHCR with a package reader account using `docker login ghcr.io`. Use the Compose file from the same commit.

```bash
set -e
cd ~/youtube-visibility-engine
docker compose pull
docker compose up -d --wait --pull never db
docker compose run --rm --no-deps --pull never backend uv run --no-sync alembic upgrade head
docker compose run --rm --no-deps --pull never backend uv run --no-sync python -m app.setup_admin
docker compose up -d --no-build --pull never
```

For a source build (for example, on an arm64 VM), use a checkout of the release commit and the default local application image names. Replace `docker compose pull` above with `docker compose pull db`, `docker compose build backend`, and `docker compose build nginx` in sequence.

Verify health:

```bash
curl -fsS https://your-domain.example/api/health
# Expected: {"status":"ok"}
```

---

## 7. Deploying Updates

Pushes to `main` automatically run the `deploy` job in [ci.yml](.github/workflows/ci.yml) once CI checks and GHCR builds succeed, using repository secrets (`DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`) and variables (`DEPLOY_KNOWN_HOSTS`, `DEPLOY_PATH`).

For manual updates, update the checkout and both image references in `.env` to the new release as in section 6. Pull the images while the current release serves traffic. For a source deployment, replace the pull with the two sequential application builds from section 6. Stop the backend before migrating to pause the old scheduler and webhook handlers. If migration fails, keep the backend stopped and follow section 9.

```bash
set -e
cd ~/youtube-visibility-engine
docker compose pull backend nginx
docker compose stop backend
docker compose run --rm --no-deps --pull never backend uv run --no-sync alembic upgrade head
docker compose up -d --no-deps --no-build --pull never backend nginx
# Refresh Nginx's upstream address if Docker replaced the backend container.
docker compose exec -T nginx nginx -s reload
```

For a frontend-only update with the same backend image and schema, pull just `nginx` and run `docker compose up -d --no-deps --no-build --pull never nginx`. The backend can serve requests throughout.

Verify the release:

```bash
curl -fsS https://your-domain.example/api/health
```

---

## 8. Backup & Restore

### Backup PostgreSQL

```bash
cd ~/youtube-visibility-engine
source .env
docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > "backup_$(date +%F).sql"
```

### Restore PostgreSQL

Stop the backend and restore into a new database. The example uses a plain SQL backup and the new database name `yve_restore`.

```bash
cd ~/youtube-visibility-engine
source .env
docker compose stop backend
docker compose exec -T db createdb -U "$POSTGRES_USER" yve_restore
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d yve_restore < backup_YYYY-MM-DD.sql
```

Point the recovery process at the restored database and keep `ENABLE_SCHEDULER=false`. Keep public callbacks paused and clear the legacy Telegram credentials during recovery. If the restored database contains workspace data, use a backend version with workspace-scoped routes and workers before reopening access.

#### Reconcile YouTube sends before resuming dispatch

1. Compare saved posting identities, video IDs, comment IDs and timestamps with YouTube. Include activity between the backup timestamp and shutdown because restored rows can predate a successful send.
2. Review every restored scheduled, in-flight or uncertain send. If YouTube confirms a match, preserve its verified comment ID and reservation. If a scheduled send definitely never left the app, cancel it and require a fresh Publish confirmation. Resolve a confirmed non-delivery through manual recovery. Leave inconclusive sends blocked.
3. If a post exists on YouTube and its local record is missing, reconstruct and verify the posting record and reservation before enabling dispatch for that identity. Keep publishing disabled for any identity whose history remains unresolved.
4. Confirm the recovered counts and outcomes, then resume the scheduler. Enable publishing only for reconciled identities.

---

## 9. Rollback & Incident Recovery

### Rollback a Failed Upgrade

1. Keep `backend` stopped (`docker compose stop backend`) and take no new callbacks while rolling back.
2. Because forward-only security/safety migrations (`6b0c2a7a8d10`, `7e8209de53fa`) guard against unsafe downgrades, restore your pre-upgrade `pg_dump` backup into a clean database rather than running `alembic downgrade` on live user data.
3. Pin the previous `BACKEND_IMAGE` and `FRONTEND_IMAGE` tags in `.env` and start with `ENABLE_SCHEDULER=false` while reconciling any sends between backup and upgrade (see Section 8).
4. Once verified, restore `ENABLE_SCHEDULER=true` and restart `backend`.

### Incident Recovery & Secret Rotation

- **Abuse or quota spike**: Set `REGISTRATION_ENABLED=false` in `.env` and restart `backend` (`docker compose up -d --no-deps backend`) to close public registration immediately without affecting existing users.
- **Compromised `JWT_SECRET`**: Rotate `JWT_SECRET` in `.env` and restart `backend` to invalidate all active user sessions immediately.
- **Compromised `TOKEN_ENCRYPTION_KEY`**: Encrypted Google OAuth tokens and workspace Telegram bot tokens cannot be decrypted with a new key. Rotate the key, clear `oauth_accounts` and `telegram_bindings` (`DELETE FROM oauth_accounts; DELETE FROM telegram_bindings;`), and ask affected users to reconnect in **Settings**.
- **Compromised Google OAuth client or API key**: Rotate credentials in Google Cloud Console, update `.env`, and restart `backend`.
- **Uncertain YouTube send**: Never delete an `uncertain` row before verifying on YouTube. Use **Settings / Queue** manual recovery once the YouTube comment ID or non-delivery is confirmed.
