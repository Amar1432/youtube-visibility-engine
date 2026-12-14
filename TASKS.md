# Implementation Plan

The [SaaS scope](SAAS_PRD.md) is approved (including S7 single-superadmin governance and per-workspace limits). S1 is complete on isolated PostgreSQL with synthetic data. S4 is complete on isolated PostgreSQL with mocked providers. S5 is complete with mocked Telegram. S6.1–S6.2 code, operator limits and burst checks are complete, and S6.3–S6.4 local verification and documentation are complete (`REGISTRATION_ENABLED=false`). Remaining release work is blocked on live VM/domain/provider credentials for S6.3 live acceptance before enabling signup in S6.4, plus S7 superadmin/user/limit management. See the [SaaS delivery plan and migration inventory](SAAS_TASKS.md).

## Private MVP deployment progress

- Channel prompt review: basic server-side checks reject a few common conflicting output formats and unsafe instructions, with review feedback in channel editing.
- Channel prompt editor prefills the inherited global prompt while retaining inheritance until edited; frontend lint and static export passed.
- Channel prompt preview: test a public video from the followed channel against the edited prompt and view the prompt and resulting comments as Markdown. The test uses generation limits and saves no drafts. All 145 backend tests passed on isolated PostgreSQL with registration disabled; Ruff, frontend lint and static export passed. Live provider verification remains open.
- Custom tones, prompt review/auto-fix, and UI network feedback: channels and global settings support saving custom tones (`custom_tones` JSONB) used across generation, preview, validation, and regeneration; prompt review explains save errors and offers suggestions with targeted single-issue auto-fix; network actions show inline button loaders and completion/failure toasts. All 153 backend tests (`REGISTRATION_ENABLED=false`), Ruff, frontend lint, and static export passed.
- Current milestone: M6 — Deployment and acceptance.
- Current task: M6.4 / M6.5 — Complete live lease-renewal, pending-work restart, and SaaS S6.3 live acceptance on the Oracle 1 GB VM (`youtube-admin`).
- Blockers: S6.3 live multi-user acceptance requires configuring `SMTP_*` and `SUPPORT_CONTACT`, resolving the two historical `posted` rows on legacy `video_id = 4` before `migrate_legacy_workspace`, and supplying a second consenting test account/bot and controlled test video.
- Next step: Configure `SMTP_*` and `SUPPORT_CONTACT` on `youtube-admin`, verify WebSub lease renewal and pending-work restart, reconcile legacy `video_id = 4` to migrate `admin` into a workspace, and run S6.3 live two-user acceptance before setting `REGISTRATION_ENABLED=true`.
- Transcript context: Heuristica transcript fetching is off by default; superadmin can enable it per workspace or globally for everyone. Initial and regenerated drafts use bounded excerpts with metadata fallback. All 121 backend tests, Ruff, frontend lint and static export passed. Live provider reliability and usage rights remain to be confirmed.
- Google sign-in: App sign-in and explicit account linking are implemented separately from YouTube publishing. Local `.env` enables registration; a database override can take precedence. Backend suite passed 109 tests before the final two focused tests were added; all four Google sign-in tests, Ruff, frontend lint and static export passed. Live callback configuration and end-to-end Google verification remain pending.
- Numeric inputs: Text-based numeric fields can be cleared and validate whole-number ranges before saving or scheduling. Frontend lint and static export passed.
- Landing page: `/welcome` is a public static page with workspace sign-in. Frontend lint and static export passed. Browser visual verification remains open because the browser access host was unavailable.
- PWA: Install metadata, app icons and a connection-only offline fallback are included in the static frontend; workspace and API data are not cached.
- Approval queue: Clear queue rejects pending and approved drafts across the workspace after confirmation; scheduled sends and history remain available.
- Local backend verification: 101 tests passed; `test_generation_runs_auto_like_and_auto_comment_only_when_publishing_enabled` fails because the expected auto-like call is not made. Frontend lint/build and backend Ruff passed.

## Milestone 1 — Backend foundation and admin access

Goal: Give later features a working database and a protected API.

### Tasks

- [x] M1.1 — Bootstrap Python 3.12, FastAPI, environment-based configuration, SQLAlchemy with a small PostgreSQL pool, and Alembic. Verify startup and migration connectivity.
- [x] M1.2 — Add the user migration and a repeatable setup step for the single admin with a hashed password.
- [x] M1.3 — Implement login, logout and shared protection for private API routes. Test short-lived JWTs in secure HTTP-only cookies, CSRF checks, rate limits, validated inputs and parameterized database access.

### Completion Criteria

- A fresh database migrates and setup can run twice without creating another admin. A valid login and logout work.
- Tests cover invalid credentials, missing or expired sessions and authenticated writes without valid CSRF protection.

## Milestone 2 — Channel monitoring and durable upload detection

Goal: Turn eligible uploads into recoverable work without OAuth.

### Tasks

- [x] M2.1 — Migrate channels and subscriptions. Add channel CRUD under `/api`, including Data API validation, unique channel IDs, resolved names, editable labels and monitoring start times.
- [x] M2.2 — Implement WebSub subscribe, renew and unsubscribe. Match mode and topic to a pending operation on `GET /webhook`, echo the plain-text challenge, and persist status, error and granted lease.
- [x] M2.3 — Start one APScheduler instance. Check renewals daily and earlier for short leases. Deactivate removed sources immediately, including while unsubscribe is pending.
- [x] M2.4 — Migrate videos and implement `POST /webhook`. Verify hub support for signed deliveries and check the signature before enqueueing work. Bound and safely parse Atom payloads, then persist active-source IDs and receipt times before acknowledgment. Keep provider calls outside the callback. [WebSub delivery verification](https://www.w3.org/TR/websub/#authenticated-content-distribution)
- [x] M2.5 — Claim pending rows after startup and on a short interval. Fetch the PRD §4 metadata asynchronously, verify source, visibility and publication time, and persist skip, unavailable and bounded retry outcomes.
- [x] M2.6 — Expose the newest-first Videos API. Test concurrent redeliveries, metadata edits, old uploads, removed sources and recovery of pending work.

### Completion Criteria

- Two channels can reach active status, renew a lease and unsubscribe one. Deliveries for the removed source create no processable work.
- A replay or title update leaves one initial generation eligible for a new public video. Older or unavailable videos show a reason. A transient failure retries after restart.
- An idle worker picks up a persisted delivery within 30 seconds of receipt.

## Milestone 3 — Draft generation and validation

Goal: Produce a ranked set of up to five distinct drafts from eligible metadata.

### Tasks

- [x] M3.1 — Check whether inferring likely audience and content style from YouTube API metadata is permitted for this use case. Seek a product decision if the prompt must change. Verify an affordable Nebius catalog model ID with a sample request using synthetic metadata. [YouTube policy guidance](https://developers.google.com/youtube/terms/developer-policies-guide)
- [x] M3.2 — Add comment versions, scores and states. Run one generation job at a time. Send only the title, category and trimmed description (2,000 characters maximum) as untrusted input in one initial context, tone and scoring request per video.
- [x] M3.3 — Validate the PRD §5 context, tones, four integer scores and rounded mean in Python. Apply the word, content and repetition checks, including normalized openings, questions and similarity above 80% against siblings and recent saved comments.
- [x] M3.4 — Batch invalid candidates into at most one replacement request. Recheck source activity before saving drafts, context, readiness time and empty or failed outcomes. Make initial draft storage idempotent across replays and restarts.

### Completion Criteria

- Sample metadata exercises all five tones, fewer valid drafts, insufficient context, malformed output and repeated text. The PRD score example yields 86.
- Replays leave a single initial draft set. An empty set has a visible reason and an exhausted replacement allowance causes no further generation.

## Milestone 4 — Review workspace and dashboard

Goal: Let the admin monitor, review and keep drafts with publishing disconnected.

### Tasks

- [x] M4.1 — Add grouped comment reads and edit, approve and reject actions. Enforce one approved version per video, clear approval on edit, rerun applicable checks, and preserve history and event timestamps. Rejecting all alternatives skips the video.
- [x] M4.2 — Regenerate just the selected tone. Retain the original on failure and require fresh approval after success.
- [x] M4.3 — Implement analytics from persisted rows. Count active subscriptions now and each event by its own timestamp. Test Asia/Kolkata day, Monday-week and month boundaries against UTC storage.
- [x] M4.4 — Build the static Next.js 15 shell with TypeScript, Tailwind CSS and shadcn/ui, admin sign-in/out, responsive sidebar and dark mode. Wire Dashboard, Channels and Videos to their APIs with the fields in PRD §3.
- [x] M4.5 — Build Approval Queue groups newest first with source links and metadata. Sort alternatives by descending score, label AI estimates, expose review actions and stack controls below each draft on mobile.

### Completion Criteria

- With OAuth disconnected, the admin can add a channel, inspect a detection and its status, review ranked alternatives, skip a video or keep one approved draft. These flows produce zero YouTube writes.
- Editing or replacing an approved version requires fresh approval. A failed regeneration preserves the original. Dashboard tests retain the approval count after posting.

## Milestone 5 — Confirmed publishing

Goal: Dispatch only the version the admin confirmed and recover safely from interrupted sends.

### Tasks

- [x] M5.1 — Add the optional publishing account and Settings API/UI. Implement Google OAuth with the PRD §6 scope, state validation, encrypted tokens, refresh and revocation. Show the connected channel and a publishing switch that defaults off.
- [x] M5.2 — Add Publish confirmation showing exact text, video and identity. Persist the confirmed version, identity and due time 30–300 seconds ahead. Support cancellation and require a new confirmation to reschedule.
- [x] M5.3 — Lock the video and reserve capacity atomically. Enforce one post per video and 20 per posting account per Kolkata calendar day, including reservations. Recheck across midnight and leave a capped draft approved.
- [x] M5.4 — At dispatch recheck text, draft checks, approval, identity, source, switch and capacity. Cancel stale work. On source removal or disconnect cancel pending posts, and on disconnect clear credentials. Require fresh confirmation after identity changes.
- [x] M5.5 — Send the top-level comment and save its YouTube ID, video, posting identity and posted time. Close alternatives on success. Surface disabled comments, authorization and quota failures in the queue.
- [x] M5.6 — Persist an in-flight marker before sending. Provide a manual recovery procedure that records a verified post by ID, releases the reservation after confirmed non-delivery, or keeps an inconclusive send blocked. Require fresh confirmation for a new attempt.

### Completion Criteria

- Mocked writes cover double-clicks, cancellation, stale approvals, removal, identity changes, midnight and the daily cap. Only the confirmed version can dispatch.
- A timeout or restart during dispatch leaves the result available for manual verification. Restarting the worker cannot resend an uncertain post.

## Milestone 6 — Deployment and acceptance

Goal: Run the complete workflow on the 1 GB Oracle VM.

### Tasks

- [x] M6.1 — Schedule cleanup of obsolete retry details and policy-required refresh or removal of stored YouTube data. Test retention and disconnect cleanup alongside local review history.
- [x] M6.2 — Package the static frontend in Nginx and the single-worker backend in its own image. Configure HTTPS and same-origin API/webhook proxying. Run both with private, volume-backed PostgreSQL in three Compose services.
- [x] M6.3 — Configure GitHub Actions to run checks before building images off-VM. Write the placeholder environment example and README covering DNS, TLS, Google API setup, both callbacks, model verification, migrations, admin setup, Compose startup and database backup/restore.
  - Deployment build verification: CI reuses the checked static export and packages both images in parallel. Local Docker packaging took 1.6 s for the export and 1.7 s for a cached backend rebuild. Both Dockerfiles built, all 76 exported files matched the Nginx image, and workflow lint, Compose validation, application lint and all 88 backend tests passed. Hosted CI and VM rollout timings are pending.
- [ ] M6.4 — Deploy from the README and exercise a backup and restore. Verify two live subscriptions, renewal and removal, and one explicitly confirmed post on a controlled test video. Match its saved ID to YouTube.
- [ ] M6.5 — Run the PRD §9 replay, review and mocked failure cases. On the 1 GB VM, measure idle pickup and receipt-to-ready times, use the queue during a small burst, and restart with pending work.

### Completion Criteria

- All five pages work over HTTPS. The controlled test produces one identifiable post. The replay, cancellation, timeout and cap cases pass.
- Idle pickup meets 30 seconds, the queue stays responsive during the burst, pending work survives a restart and the OS kills no service for lack of memory.
- A restored database retains verified decisions and sends. CI builds the deployable images after tests pass.

## Progress Maintenance

After each implementation session, check off verified tasks, update the current milestone, task and next step, and record unresolved blockers or important implementation notes. Keep Current Progress brief and omit a historical session log.
