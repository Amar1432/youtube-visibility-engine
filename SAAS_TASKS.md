# SaaS delivery plan

**[SaaS scope](SAAS_PRD.md) approved.** S1 is complete on isolated PostgreSQL with synthetic data. S4 is complete on isolated PostgreSQL with mocked providers. S5 is complete with mocked Telegram. S6.1–S6.2 code, operator limits and burst checks are complete, and S6.3–S6.4 local verification and runbooks are complete (`REGISTRATION_ENABLED=false`). Remaining work requires the live target VM, HTTPS domain, SMTP sender, provider credentials and consenting test accounts/bots (S6.3 live acceptance and enabling signup in S6.4). Current private-app deployment work and its outstanding live checks are tracked in [TASKS.md](TASKS.md).

## S1 · Establish ownership and migrate the private account

- [x] S1.1 Record the approved scope in the governing PRD and project instructions. Inventory unscoped routes, scheduler queries, singleton settings and credential lookups, Telegram commands and every YouTube write path. Keep self-service registration closed until release acceptance.
- [x] S1.2 Add personal workspaces, unique workspace follows and workspace/video processing records. Keep canonical channel, lease and public video rows shared. Constrain parent-child ownership, workspace settings, identity bindings and posting reservations in PostgreSQL. Separate per-user timestamps and generation state from shared metadata.
- [x] S1.3 Rehearse Alembic migration on a restored copy. Pause workers and callbacks for cutover, assign existing records to the known legacy owner, preserve login, IDs, posted history, uncertain sends and reservations. Cancel unsent schedules for fresh confirmation, turn off publishing and automation, and require verified Telegram pairing. Document the verified-email enrollment handoff for the username-only admin. Stop on ambiguous ownership.
- [x] S1.4 Compare before/after counts and links for follows, drafts, settings, replies and send outcomes. Test fresh install, migrated install and backup restore with dispatch disabled. Reconcile external sends before resuming dispatch after any restore.

**Exit check.** A second empty workspace receives no legacy data or credentials. The legacy owner can inspect historical decisions. Restarting after migration produces zero unconfirmed sends.

### Workspace schema verification

- Alembic revision `5d82daf95325` adds workspace follows and video processing beside the shared channel, lease and video tables. It adds nullable ownership to legacy settings, OAuth accounts and drafts. Replies inherit ownership through their parent draft.
- PostgreSQL enforces the workspace/video and posting-channel/video reservation rules on scoped comments, including uncertain and posted outcomes. S4 wires those constraints into scheduling and dispatch and enforces the daily cap.
- The backend suite passed 37 tests on isolated PostgreSQL. Ruff, Alembic schema comparison and the pre-provisioning downgrade and re-upgrade passed.

### Legacy ownership migration and rehearsal

1. Stop the backend process, which pauses API writes, the scheduler and public callbacks. Take a PostgreSQL backup with the backend stopped and restore it into a separate disposable database. Keep the application process stopped for the rehearsal. Confirm the maintenance process points to the restored database.
2. Run Alembic first, then run the ownership command with the exact legacy username. From `backend/`, using the restored database configuration:

   ```sh
   uv run alembic upgrade head
   ENABLE_SCHEDULER=false TELEGRAM_BOT_TOKEN= TELEGRAM_CHAT_ID= TELEGRAM_WEBHOOK_SECRET= \
     uv run python -m app.migrate_legacy_workspace --owner legacy-admin
   ```

3. Compare IDs and links for the owner, follows, videos, drafts, replies and provider accounts. Verify unsent schedules have been canceled, in-flight sends are uncertain, posted IDs and reservations are still present, and publishing and automation are off. If the command stops on ambiguous ownership or a comment lacks a posting identity, reconcile the legacy records before retrying. Restore the pre-cutover backup to undo a completed assignment.
4. For eventual cutover, clear the legacy Telegram configuration and require a new verified pairing. Keep the workspace database offline until the workspace-scoped routes and workers are ready. Reconcile uncertain sends before enabling dispatch.

The command passed against a dump restored from the pre-workspace revision with synthetic legacy data. It preserved the original admin ID, credentials and posted history. It cleared pending schedules, preserved the interrupted send's reservation and disabled publishing and automation. The backend suite passed 39 tests and Ruff passed.

The legacy owner keeps the original username and password. S2.1 adds email enrollment from the authenticated legacy account using an expiring, one-use verification link. Verification attaches the email to the same user ID and workspace. An email already linked to another user cannot claim the workspace.

### Migration acceptance and restore recovery

- A fresh database migrated to head and bootstrapped an admin. A separate backup from the pre-workspace revision migrated successfully, then the migrated database was backed up and restored again.
- Compared IDs, relationships and retained fields for users, follows, WebSub leases, videos, drafts, settings, replies and posting identities. The original admin signed in on the restored copy and could read the report. A second workspace was empty when queried by ownership. Request-level isolation is covered by S2.2.
- Two restored app startups kept the scheduler stopped. The recovery and dispatch functions made zero mocked YouTube writes. The approved draft, uncertain reservation and verified post each retained its expected outcome. All 39 backend tests and Ruff passed.
- Reconciliation against real YouTube posts requires a production recovery window. The rehearsal used synthetic data and mocked outbound writes. [Restore and reconciliation procedure](DEPLOYMENT.md#restore-postgresql)

### Migration inventory from the private app

Paths below are relative to `backend/app/`.

| Area | Current behavior and migration target |
| --- | --- |
| Access | `setup_admin.py` provisions the private login. `auth.py` and `routes/auth.py` authenticate a user. There is no registration endpoint. Add the workspace lookup before exposing signup. |
| Monitoring | `routes/channels.py` changes labels, activity and schedules by shared channel. `routes/webhook.py` records shared deliveries. `jobs.py` renews leases, claims videos, tracks eligibility and cleans retained data globally. Split shared ingestion from private follow state and processing. |
| Review and reporting | `routes/videos.py`, `routes/analytics.py` and `routes/comments.py` list, count and mutate shared records. Scope grouped reads, custom drafts, comparison history, review, regeneration, reports, manual reply checks and uncertain-send recovery by owner. |
| Settings and replies | `services/app_settings.py` selects the first settings row. `routes/settings.py` changes it and can reschedule the single reply checker. `services/replies.py` polls posted comments. Track preferences and due work per owner with the existing scheduler. |
| Google credentials | `routes/oauth.py` uses the first account and can cancel scheduled comments globally. Settings, publish reservation, dispatch and like operations also select the first account. Bind callbacks, tokens, cancellations and refreshes to the owner. |
| Comment writes | The web Publish handler in `routes/comments.py` schedules a send. Telegram Approve and /comment in `routes/telegram.py` also schedule sends. `services/draft_generation.py` can schedule a draft directly when auto-reply is enabled. All reach `services/publishing.py`, which calls `post_top_level_comment`. Retain only separate web confirmation as a source of publish authorization. |
| Like writes | The web video like route, Telegram /like and inline Like, and generation-time auto-like call `rate_video`. Disable every entry point for the SaaS release. |
| Telegram | `services/telegram.py` sends alerts and replies with deployment credentials. `routes/telegram.py` uses a shared webhook secret and allow-list. Replace both inbound and outbound routing with a verified workspace binding. |

## S2 · Register and onboard users (requires S1)

- [x] S2.1 Implement email/password registration and atomic workspace provisioning, email verification/resend, recovery and session invalidation. Add verified email enrollment for the existing username-only owner. Reuse password hashing, HTTP-only sessions and CSRF protection. Handle repeated and concurrent requests, email delivery failure and expired links.
- [x] S2.2 Establish a required workspace context for private APIs. Apply it to channels, videos, comments, settings, analytics, reports, replies and operational recovery. Remove singleton fallback behavior. Exercise direct IDs, nested resources, list filters and empty states with two users.
- [x] S2.3 Build statically exported registration, verification, recovery and onboarding screens. Show checklist progress from saved state, with first follow, optional Google and Telegram setup, and a return path to the queue.

**S2.1 verification.** The email account APIs passed concurrent registration and verification, replay, expiry, mail failure and retry, legacy enrollment, and session invalidation checks on PostgreSQL. All 43 backend tests, Ruff and Alembic schema comparison passed. Mail delivery was mocked. Public signup defaults off. Live email delivery remains scheduled for S6.3.

**S2.2 verification.** Two signed-in users shared one public source and video while keeping independent channel labels, queue context, drafts, replies, counts and settings. Known foreign IDs returned 404 on review and recovery routes, and unfollowing or rejecting in one workspace left the other workspace intact. All 44 backend tests and Ruff passed on isolated PostgreSQL.

Scoped follows are persisted. WebSub lease activation and delivery fan-out are tracked in S3. New workspace publishing and Google connection stay closed until S4. An unmigrated legacy admin still uses explicitly unassigned records. Scheduled legacy processing and Telegram callbacks stop using the private-app flow once the legacy owner has a workspace.

**S2.3 verification.** Next.js exported the registration, verification, recovery and onboarding routes. A local Chrome run used the real account API with captured email links and synthetic YouTube metadata. It exercised account creation, sign-in, a first follow that survived reload, navigation to the approval queue, and password reset at a mobile viewport. ESLint, the static build, Ruff and all 44 backend tests passed. Workspace setup shows the saved YouTube connection state and identifies Telegram as optional. The live connection and pairing flows are covered by S4 and S5.

**Exit check.** Two users register and resume separate workspaces after logout. Duplicate signups cannot provision another workspace for the same email. Unverified users cannot consume provider resources. Neither user can read or change the other's objects using a known ID.

## S3 · Monitor and draft per follower (requires S2)

- [x] S3.1 Split follow CRUD from shared WebSub lifecycle. Serialize first-follow/last-unfollow transitions, including re-follow during pending unsubscribe. Verify topic, signature and lease before accepting the applicable callback.
- [x] S3.2 Fetch shared metadata once per delivery-processing cycle. Persist replay-safe fan-out, then claim eligible workspace/video work with bounded retries. Use the owner's category, language, prompt and recent drafts. Scope review transitions, reply polling, reports and retention cleanup to their owner.
- [x] S3.3 Stop pending work for a removed follow. Add configurable follow and generation limits, bounded batches and fair scheduling. Surface limit and retry states to the affected user.

**S3.1 verification.** Two concurrent follows share one subscription. Removing the final follower requests unsubscribe. A re-follow during verification waits for the outstanding unsubscribe to finish or time out. The scheduler retries due requests from PostgreSQL. Verified deliveries require a current lease and the configured signature check. The callback stores canonical workspace deliveries in the `received` state for S3.2. All 46 backend tests and Ruff passed with a mocked hub. Live hub verification remains part of release acceptance. [WebSub verification and delivery](https://www.w3.org/TR/websub/#h-verification-details)

**S3.2 verification.** One verified upload fetches metadata once and creates one durable item for each eligible follower. Replays and title updates preserve the original draft sets. Generation uses each workspace's category, language, prompt and recent drafts. Tests cover late follows, retry and restart recovery, a follow removed during generation, isolated reports and review actions, per-workspace reply polling and retention. All 50 backend tests and Ruff passed against isolated PostgreSQL with mocked providers.

**S3.3 verification.** Concurrent additions respect the workspace follow cap. The worker processes bounded batches and gives the least recently served workspace the next turn. Automatic and manual draft attempts share a daily workspace limit. Channels and Videos show retry or resume times. Removing the final eligible follower stops future metadata lookups for the upload. All 54 backend tests, Ruff, frontend lint and static export passed. Limits still need calibration on the release VM.

**Exit check.** Two users following the same source receive independent drafts and counts. Replay, a metadata update and restart preserve one initial set per eligible follower. Late follow skips old uploads. Removing one user during generation leaves the other user's work and lease intact.

## S4 · Connect Google and confirm publishing (requires S3)

- [x] S4.1 Bind OAuth start, callback, refresh, replacement and revocation to workspace and session as applicable. Reject replay, mismatched state and conflicting posting-channel bindings. Show connection failures and the selected identity in Settings.
- [x] S4.2 Replace global video reservations with workspace/video and identity/video enforcement. Count reservations and posts for the actual posting channel across reconnects and midnight. Carry workspace, exact version and identity through confirmation, dispatch and manual recovery.
- [x] S4.3 Test concurrent confirmations, identity swaps, cancellation, cap exhaustion, uncertain sends and re-linking. Recheck pending sends on disconnect or source removal and preserve other users' scheduled work.

**S4.1 verification.** Google consent is bound to the signed-in workspace and app session using expiring, one-use state and PKCE. Tests cover replay, expired state, competing channel claims, scoped refresh, replacement, logout and disconnect during a callback. Settings shows the selected channel and connection errors. All 61 backend tests, Ruff, frontend lint and static export passed with mocked Google responses. Live consent and revocation remain release checks.

**S4.2 verification.** Approval records the text. Publish shows the destination and posting channel and requires a short-lived confirmation tied to that approval and OAuth connection. Two workspaces can post once each to the same video with distinct identities. Reservations and the Asia/Kolkata daily cap follow the posting channel across workspace changes. The worker records an in-flight marker before calling YouTube and keeps interrupted sends blocked for owner recovery. All 67 backend tests, Ruff, frontend lint and static export passed with mocked YouTube writes. [YouTube comment response](https://developers.google.com/youtube/data/reference/rest/v3/commentThreads)

**S4.3 verification.** Concurrent confirmations respect the daily posting cap. Cancelling releases the reservation and requires a fresh confirmation. Disconnecting or unfollowing after the worker records an in-flight marker prevents the pending write and preserves the other workspace’s schedule. A timed-out send keeps its original identity reserved through account swaps and relinking until its owner resolves it. Successful and manually verified posts close only the owner’s alternatives. The suite passed with mocked Google, YouTube and WebSub calls. Live publishing remains a release check.

**Exit check.** Approving creates zero writes. Two users with distinct posting identities can each confirm once on one video. Repeated clicks and worker restarts cannot resend. An uncertain send stays blocked for reconciliation.

## S5 · Connect Telegram (requires S2 and S3, uses S4 for publishing links)

- [x] S5.1 Replace deployment-wide bot token and chat allow-list with encrypted per-workspace credentials, verified private-chat pairing, test alert, notification preferences, rotation and disconnect in Settings.
- [x] S5.2 Route draft and reply alerts through the owner's verified binding. Authenticate inbound webhooks per bot, deduplicate update IDs, validate sender plus chat, and resolve every action inside that workspace. Bound delivery retries and recheck the binding before each send.
- [x] S5.3 Replace current approve-and-schedule buttons and custom-comment scheduling with review and a link to web confirmation. Disable legacy like and automatic write paths for the SaaS release, including previously issued buttons.

**S5.1 verification.** Workspaces can connect a dedicated bot, confirm a private chat using an expiring one-use code, save preferences, send a test alert, rotate the token and disconnect. Tests cover two independent bots, duplicate ownership, replay, expiry, wrong destinations, stale webhooks and delivery failures. The browser walked through setup and the test alert against the real API with mocked Telegram. All 77 backend tests, Ruff, frontend lint and the static export passed. Live Telegram verification remains a release check. [Telegram Bot API webhooks](https://core.telegram.org/bots/api#setwebhook)

**S5.2 verification.** Draft and reply alerts queue in PostgreSQL and recheck the confirmed chat and notification preferences at delivery. Delivery retries stop after three attempts or one hour. Tests covered two bots on a shared video, wrong senders, cross-workspace targets, concurrent replays, expiry, re-pairing, rotation and reply delivery. All 80 backend tests, Ruff, frontend lint and the static export passed. Existing message-only bots can deliver alerts with a web queue link and can enable review buttons by reconnecting and pairing again. Live Telegram verification remains in S6.3.

**S5.3 verification.** Draft alerts offer review-only Approve/Reject buttons and a link to the web review queue, where publishing requires separate confirmation. Legacy `/comment`, `/like`, `approve:`, `reject:`, `like:` actions on both the legacy and workspace webhooks, the `/api/videos/*/like` endpoint, and automatic reply/like settings are retired and produce zero YouTube writes. All 82 backend tests, Ruff, frontend lint and the static export passed with mocked Telegram. Live Telegram verification remains in S6.3.

**Exit check.** Two bots deliver only their owner's alerts. Wrong sender, wrong chat, expired code, stale buttons, cross-workspace targets and replay produce no unauthorized action. Disconnecting one bot stops its deliveries while the other still receives alerts.

## S6 · Operate and release (requires S1–S5)

- [x] S6.1 Implement account closure, credential revocation, deletion and retention. Test deletion during queued work and on shared sources. Set support contact, privacy and retention notices, transactional email delivery, production Google consent configuration and any required provider verification before public signup.

**S6.1 verification.** Confirmed account closure (`POST /api/auth/close`) invalidates sessions, revokes and deletes Google OAuth and Telegram bindings, unsubscribes exclusive channels while preserving shared sources, deletes drafts and queued work, scrubs preserved `posted`/`uncertain` send records needed for daily caps and reconciliation, and purges closed accounts after `closed_account_retention_days` (default 30 days). `GET /api/auth/notices` and `/privacy` expose the support contact and retention schedule, and Settings includes the confirmed account-closure flow. All 84 backend tests, Ruff, frontend lint and static export passed with mocked Google/Telegram/hub calls. Live `SUPPORT_CONTACT`, SMTP delivery, production Google consent configuration and provider verification remain pre-signup release checks in S6.3.
- [x] S6.2 Set operator limits for registration, follows, generation and provider usage from measured VM and provider budgets. Test a burst across accounts, idle pickup within 30 seconds, queue responsiveness, bounded memory and restart recovery on the 1 GB target.

**S6.2 verification.** Added and tested operator capacity limits calibrated to the 1 GB Compose budget (`256m` DB, `384m` backend, `128m` Nginx) and YouTube/Nebius quotas: `MAX_ACTIVE_ACCOUNTS=50`, `MAX_MONITORED_CHANNELS=200` (shared channels stay joinable at cap), `WORKSPACE_FOLLOW_LIMIT=20`, `WORKSPACE_DAILY_GENERATION_LIMIT=30`, `GLOBAL_DAILY_GENERATION_LIMIT=250`, `DAILY_PUBLISH_LIMIT=20`, `GLOBAL_DAILY_PUBLISH_LIMIT=100`, `VIDEO_METADATA_BATCH_SIZE=10`, `VIDEO_GENERATION_BATCH_SIZE=2`, and `VIDEO_WORKER_INTERVAL_SECONDS=10` (ensuring idle pickup within 30s). A concurrent 4-account / 8-upload (16 workspace items) burst test verified sub-second `/api/videos` and `/api/comments` queue responsiveness during worker execution, fair bounded batching, stale `generating` claim recovery, and `publishing` `in_flight_at` -> `uncertain` restart recovery without duplicate sends. Peak backend process RSS measured locally was `154.09 MB` (within the `384 MB` container limit). All 87 backend tests and Ruff passed with mocked providers. Live 1 GB VM `docker stats` and end-to-end burst checks remain in S6.3 / M6.5.
- [ ] S6.3 Run backend pytest and Ruff, frontend lint and static build, PostgreSQL migration/restore and the two-user scenarios above. Exercise a real signup email, WebSub lease, private Telegram test alert per user and separately confirmed Google post on a controlled video. Verify the returned comment ID. Use mocked writes for failure and concurrency tests.

**S6.3 verification.** Local checks passed: 88 backend tests (including `test_two_user_end_to_end_saas_acceptance`), Ruff, frontend ESLint, static Next.js build (`16/16` pages), and fresh PostgreSQL Alembic migration (`9c4f1d2e8a01`), `pg_dump`, and `psql` restore. On the live Oracle 1 GB VM (`youtube-admin`), deployed `9c4f1d2e8a01`, verified HTTPS responses on all routes (`/`, `/channels`, `/videos`, `/queue`, `/reports`, `/settings`, `/privacy`, `/api/health`, `/api/auth/notices`), verified `pg_dump` backup/restore (`1|5|114|492|1`), verified live WebSub state (`4` active leases, `1` unsubscribed), matched live YouTube comment `Ugyi5-gpG_Thbu3MZdJ4AaABAg` on `wG1PyPUkuUo`, and observed `~98.3 MiB` total container memory (`42.04 MiB` backend, `10.34 MiB` nginx, `45.96 MiB` db) and `17.2s–41.2s` receipt-to-ready times. Remaining live items: configure `SMTP_*` and `SUPPORT_CONTACT`, exercise live signup email, WebSub lease renewal, pending-work restart, private Telegram test alerts per user, and a two-user confirmed post on a controlled video.
- [ ] S6.4 Update README, deployment guide and placeholder environment example for installation, upgrade, OAuth/email/Telegram setup, secrets, backups, rollback and incident recovery. Enable public signup only after recording acceptance results.

**S6.4 status.** Updated [README.md](README.md), [DEPLOYMENT.md](DEPLOYMENT.md), and [.env.example](.env.example) for installation, upgrade, SMTP/OAuth/Telegram setup, calibrated operator limits, backups, rollback, and incident recovery. `REGISTRATION_ENABLED` remains `false` until live S6.3 acceptance results are recorded.

**Release dependencies.** Live acceptance needs a target VM, HTTPS domain, email sender, provider credentials and consenting test accounts/bots. The private MVP's M6.4/M6.5 are still open. Reuse their deployment and recovery checks during SaaS acceptance and record which were exercised.

## S7 · Superadmin, Limits & User Management (requires S1–S6)

- [x] S7.1 Add the single-superadmin role and authorization boundary. Add `is_superadmin` (`BOOLEAN NOT NULL DEFAULT false`) to `users` with a PostgreSQL partial unique index (`WHERE is_superadmin IS TRUE`) enforcing at most one superadmin. Assign the existing `admin` owner as the sole superadmin in the Alembic migration (and preserve idempotency in `setup_admin.py`). Add `require_superadmin` and `require_superadmin_write` (authenticated, active, `is_superadmin`, plus CSRF on writes) in `auth.py`, expose `is_superadmin` in `UserResponse` (`/api/auth/me`), and prevent creating a second superadmin or suspending/closing the superadmin account.
- [x] S7.2 Support operator-editable global default limits and per-workspace limit overrides. Add a singleton `platform_limits` table seeded/fallback-initialized from `.env` defaults (`registration_enabled`, `max_active_accounts`, `max_monitored_channels`, `workspace_follow_limit`, `workspace_daily_generation_limit`, `global_daily_generation_limit`, `daily_publish_limit`, `global_daily_publish_limit`) and nullable override columns (`follow_limit`, `daily_generation_limit`, `daily_publish_limit`) on `workspaces`. Update follow enforcement (`routes/channels.py`), generation claiming/status/regeneration (`services/workspace_videos.py`, `routes/videos.py`, `routes/comments.py`), publishing capacity/settings (`services/publishing.py`, `routes/comments.py`, `routes/settings.py`), and registration/channel caps (`routes/accounts.py`, `routes/channels.py`) to resolve `COALESCE(workspace_override, platform_default)`. Add superadmin endpoints to view/update global defaults, set or clear (`NULL`) per-workspace overrides, and reset a workspace's today `generation_attempts` to `0`.
- [x] S7.3 Add superadmin user and workspace management endpoints under `/api/admin`.
  - List/inspect users and workspaces with non-sensitive metadata only (`id`, `email`, `username`, `is_active`, `is_superadmin`, `email_verified_at`, `created_at`, `closed_at`, `workspace_id`, active follow count, today's generation attempts and effective limit, today's publish usage and effective limit, and `oauth_connected` / `telegram_connected` booleans). Never expose another user's OAuth tokens, posting channel credentials/actions, Telegram tokens/chats, custom prompts, drafts, or replies.
  - Create user accounts directly (bypassing closed public signup) with verified email and atomic workspace provisioning, accepting an explicit password or generating a compliant random password returned once in the response.
  - Update user accounts (normalized unique `email`, suspend/reactivate via `is_active` while bumping `session_version` and pausing scheduler generation/dispatch for suspended users).
  - Reset or generate a new password for a user (bumping `session_version` to revoke existing sessions, returning any generated password once without logging or storing plaintext; optionally send reset link when SMTP is configured).
  - Delete/close user accounts using `close_account` (revoking integrations, deleting drafts/queued work, unsubscribing exclusive channels, and retaining only scrubbed cap/reconciliation records), rejecting any attempt to close the superadmin.
- [x] S7.4 Build the statically exported Superadmin Console (`/admin`). Show the `Admin` link in `AppShell` only when `user.is_superadmin` is true and block non-superadmins from rendering admin controls. Include: (a) global default limits and public signup toggle (`registration_enabled`), (b) users/workspaces table with status, usage vs. effective limits, and boolean integration badges, (c) create-user form with optional password generation and one-time copyable credential display, and (d) per-user/workspace management controls to edit email, suspend/reactivate, reset or generate a password, override or clear per-workspace limits, reset today's generation limit, and confirm account deletion/closure.
- [x] S7.5 Verify authorization, limit precedence, privacy isolation and state transitions. Add backend tests covering: `403` for regular users on all `/api/admin/*` routes, single-superadmin constraint and self-suspend/delete protection, `NULL`-to-global-default fallback and per-workspace override precedence across follows/generation/publishing, resetting today's generation counter, session invalidation and worker skip on user suspension and password reset/generation, account closure cleanup, and explicit assertions that no `/api/admin/*` payload exposes OAuth tokens, Telegram tokens/chats, custom prompts, or drafts. Run backend `pytest`, `ruff`, frontend `lint`, and Next.js static export (`bun run build`).

**S7 verification.** Alembic revision `b4f2d8e1c309` adds `users.is_superadmin` with partial unique index `uq_users_single_superadmin`, `platform_limits`, and per-workspace limit override columns. Backend `ruff check app tests` and all `92` pytest tests passed on local PostgreSQL (including `test_superadmin.py`), and frontend `bun run lint` and static `bun run build` (`18/18` pages including `/admin`) passed. Local code changes are ready to build and deploy to `youtube-admin`.

**Exit check (S7).** Only the single `admin` account can access `/api/admin/*` and `/admin`. Superadmin can create, update, suspend/reactivate, reset/generate passwords for, and close user accounts, adjust global default limits and per-workspace overrides, and reset a workspace's daily generation count—while remaining completely blocked from reading or acting with another user's Google OAuth, Telegram, or draft data.
