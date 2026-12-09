# YouTube Visibility Engine SaaS requirements

**Approved scope · 6 December 2026.** The current [PRD](PRD.md) governs the private app. This document governs the changes for a self-service release. The [delivery plan](SAAS_TASKS.md) lists dependencies and acceptance tests.

## First session

1. A visitor registers with email and password, verifies their email and lands in an empty personal workspace. They can sign out, return and recover a forgotten password. The existing admin keeps access to their own history.
2. The Channels step invites the user to add a public YouTube channel by ID, including one they own. Show the resolved name and monitoring status. “Follow” means monitor uploads inside this app. It requires no Google connection and makes no subscription change on YouTube.
3. Once an eligible upload arrives, the user can review, edit, regenerate, reject or approve drafts. The dashboard shows their counts. A user waiting for a first upload sees the source status and can continue setup.
4. In Settings the user can connect their Google account, check the displayed YouTube channel, then enable publishing. Approval saves the exact draft. A separate Publish confirmation shows that text, destination video and channel.
5. The user can connect their Telegram bot and private chat, send a test alert and choose draft-ready and reply alerts. They can skip either integration, resume setup later, or disconnect one independently.

## Approved release decisions

| Topic | First release |
| --- | --- |
| Account model | One owner and one personal workspace per account, plus a single operator superadmin. Free registration with operator-configured global defaults and per-workspace limit overrides. Paid plans, billing, team invitations and multi-admin roles remain deferred. |
| Google | Email/password and Google sign-in for app access; Google signup follows the registration switch and capacity limits. Existing accounts link Google only after the owner signs in. Google OAuth for YouTube publishing is a separate optional connection. One active posting channel per workspace. A posting channel can be linked to only one workspace at a time. |
| Multiple users following the same channel | Share public feed delivery and metadata retrieval. Each follower gets private settings, processing, drafts and review history. |
| Posting on the same video | Different users may each explicitly post once using distinct identities. Enforce one successful top-level post per workspace/video **and** per posting-channel/video across reconnects. Keep the existing 20-per-posting-channel daily cap and Asia/Kolkata calendar. |
| Telegram | Bring your own bot and pair one private chat. Allow alerts and draft review. Approving via a verified private Telegram button auto-schedules publishing when Google OAuth publishing is enabled (falling back to approved if disconnected, disabled, or capped). Defer group chats. |
| Hosting and service costs | Start with the existing static frontend, PostgreSQL, one API worker, one scheduler and one concurrent generation job. The operator supplies Google OAuth client credentials, the public YouTube data key, model credentials and transactional email delivery. Set launch limits against measured capacity before opening registration. |

## Ownership and behavior

| Shared service data | Private workspace data |
| --- | --- |
| Canonical public channel ID, public metadata, WebSub lease and verified source deliveries | Follow record, display label, category, monitoring start and active status |
| Canonical public video ID and fetched metadata | Per-workspace video status, generated context, drafts, approvals, reservations, confirmed sends, reply history and reports |
| Application credentials, capacity limits and scheduler | Encrypted Google tokens, connected channel, publishing switch, Telegram credentials and pairing, alert preferences, language, prompt, publishing delay and reply polling preferences |

Derive ownership from the authenticated session. Scope reads, mutations, aggregates, deduplication against recent drafts and recovery actions to that workspace. A resource belonging to another user must behave like an unknown resource. Workers resolve the owner from durable work records. Public callbacks derive it from verified server-side bindings. Keep tokens, bot URLs containing tokens, and pairing or recovery secrets out of responses, logs and static assets.

**Draft context.** Transcript context is off by default; the superadmin may enable it for individual workspaces or globally for all users. When enabled for public videos, fetch available transcript text without YouTube OAuth and use a bounded excerpt as untrusted source material for context and comment generation. Generate topic and key points with the suggestions; fall back to metadata if a transcript cannot be retrieved. Do not persist transcripts.

**Monitoring.** The first follower starts a shared lease. Each eligible follower gets one durable work item per video, including after replay or restart. Compare publication time against that follower’s start time. A later follower starts with new uploads. Removing a follow immediately stops that user's processing and cancels their scheduled sends. Unsubscribe upstream only after the final active follow ends. Recheck eligibility before saving drafts or sending alerts.

**Publishing.** Bind expiring, one-use OAuth state to the initiating user and session. Show the resolved posting channel after consent and leave publishing off. An edit, regeneration, disconnect or identity change invalidates affected confirmations. Reserve capacity atomically and recheck ownership, exact text, approval, identity, follow, limits and switch at dispatch. Keep the existing 30–300 second delay, cancellation and manual verification for uncertain sends. Preserve duplicate protection and reservations across restarts and identity relinking. Web approval, alerts, or background jobs alone cannot authorize a write unless authorized via Web Publish confirmation, an explicit Approve button click from the verified paired private Telegram chat, or the user's explicit opt-in Auto-comment / Auto-like Settings toggles (both off by default) while Google OAuth publishing is enabled.

**Telegram.** Accept the bot token through authenticated Settings, encrypt it, validate the bot identity and prevent duplicate active bindings. Give the owner a short-lived, single-use pairing code to send in a private chat. Show the detected destination and require acceptance in Settings before delivering private content. Authenticate each bot webhook and match its binding, chat, sender and target workspace on every action. Replayed updates have at most one effect. Unlinking or rotating a bot invalidates old callbacks and pending alerts for that binding. Show a recoverable connection error if delivery fails.

**Account lifecycle.** Verification and reset links expire after one use. A reset invalidates existing sessions. Rate-limit registration, login and recovery. On account closure, confirm the action, disable sessions and jobs, revoke integrations and remove private data under the published retention schedule. Preserve only the minimum records required to reconcile uncertain sends and enforce posting limits under that schedule. Other users keep their follows and history.

**Superadmin & operator governance.** Exactly one superadmin account (`is_superadmin = true`, assigned to the existing `admin` owner) is permitted and cannot be suspended, closed, or duplicated through the UI. The superadmin may manage global default limits, per-workspace limit overrides (`follow_limit`, `daily_generation_limit`, `daily_publish_limit`), reset a workspace's daily generation count, and create, update, suspend/reactivate, reset/generate passwords for, or close other user accounts. All superadmin actions must respect workspace privacy and Google OAuth boundaries: the superadmin can inspect account identity, status, follow counts, usage counters, and boolean integration states, and must never view or use another user's Google OAuth tokens, posting identity/channel writes, Telegram bot credentials/chats, custom prompts, or comment drafts and replies.

## Release acceptance

Two independently registered users follow the same source with different preferences. One upload produces one review queue entry for each. Each user sees only their own drafts, replies, counts and alerts. Removing one follow leaves the other active. Either can complete review with both integrations disconnected. Connecting, rotating or disconnecting one integration affects only its owner. Only the exact draft separately confirmed by its owner can dispatch. The [task acceptance checks](SAAS_TASKS.md) cover migration, retries, external integrations and VM capacity.
