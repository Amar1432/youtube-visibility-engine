# Application Pages & Content Inventory

Complete reference of all screens, data fields, and interactive controls in **YouTube Visibility Engine** for UI/UX redesign.

---

## Global Shell & Auth Gate (`frontend/components/app-shell.tsx`)

### Unauthenticated View (Login Screen)
- **Header:** `YouTube Visibility Engine` + *"Sign in with your private admin account."*
- **Form (`POST /api/auth/login`):**
  - `Username` text input (`autoComplete="username"`, required)
  - `Password` password input (`autoComplete="current-password"`, required)
  - `Sign in` submit button
  - Inline error message

### Authenticated Shell
- **Primary Navigation (Sidebar + Mobile Drawer):**
  1. `Dashboard` (`/`)
  2. `Channels` (`/channels`)
  3. `Videos` (`/videos`)
  4. `Approval Queue` (`/queue`)
  5. `Reports` (`/reports`)
  6. `Settings` (`/settings`)
- **Global Actions:**
  - Quick Light/Dark theme toggle (`Sun` / `Moon`)
  - `Sign out` (`POST /api/auth/logout`)
  - Mobile menu open/close toggle (`Menu` / `X`)

---

## 1. Dashboard — `/` (`frontend/app/page.tsx`)

- **Header:**
  - Title: `Dashboard`
  - Subtitle: *"Monitoring and review summary (Asia/Kolkata calendar boundaries)."*
  - Period selector buttons: `Today`, `This week`, `This month`
- **Analytics KPI Grid (`GET /api/analytics?period=day|week|month`):**
  1. `Active subscriptions` — *Live WebSub channels*
  2. `Videos detected` — *Asia/Kolkata boundary*
  3. `Comments generated` — *By creation timestamp*
  4. `Comments approved` — *Retained after posting*
  5. `Comments posted` — *Confirmed YouTube writes*
- **Automation, Language, Prompt & Polling Panel (`frontend/components/automation-settings-card.tsx`):**
  - Status badge: `Publishing ON` / `Publishing OFF` (plus warning if auto-reply/auto-like are enabled while publishing is OFF)
  - `Comment language` select: `English`, `Hindi (हिंदी)`, `Hinglish (Roman Hindi + English)`
  - `Reply polling interval (seconds, 60–86400)` number input (disabled when polling is off)
  - `Publish delay (seconds, 30–300)` number input
  - Checkboxes:
    - `Enable comment polling`
    - `Auto-reply (most relevant)`
    - `Auto-like new videos`
  - `Comment generation prompt` textarea (`(default)` / `(custom)` indicator) + `Reset to Default` button
  - `Save Control Panel Settings` button (`PATCH /api/settings`) + save/error feedback

---

## 2. Channels — `/channels` (`frontend/app/channels/page.tsx`)

- **Header:**
  - Title: `Channels`
  - Subtitle: *"Monitor public YouTube channels via WebSub push notifications."*
- **Add Channel Form (`POST /api/channels`):**
  - `Channel ID (UC...), @handle, or URL` input (required)
  - `Display name (optional)` input
  - `Category (e.g. Nutrition)` input
  - `Add channel` submit button
- **Monitored Channels List (`GET /api/channels`):**
  - Per-channel card:
    - `display_name`, `category` badge, `subscription.status` badge (`active`, `pending`, `unsubscribing`, `failed`, `expired`)
    - `resolved_name` and `youtube_channel_id` (monospace)
    - `next_renewal_at` and `lease_expires_at` (IST)
    - `subscription.last_error` (if present)
    - Actions:
      - `Edit` → expands inline `Display name` + `Category` inputs with `Save` (`PUT /api/channels/{id}`) and `Cancel`
      - `Remove` (`DELETE /api/channels/{id}`)

---

## 3. Videos — `/videos` (`frontend/app/videos/page.tsx`)

- **Header:**
  - Title: `Videos`
  - Subtitle: *"Newest detections first, with metadata and processing status."*
- **Detected Videos List (`GET /api/videos`):**
  - Per-video card:
    - `title` (or `(Pending metadata: <youtube_video_id>)`)
    - `processing_state` badge (`ready`, `eligible`, `pending`, `processing`, `generating`, `failed`, `unavailable`, `skipped`, etc.)
    - `channel_name`, `published_at` (IST), `view_count`
    - `status_reason` (if present)
    - Actions:
      - `Like` / `Liked` button (`POST /api/videos/{id}/like`)
      - `Watch on YouTube` external link

---

## 4. Approval Queue — `/queue` (`frontend/app/queue/page.tsx`)

- **Header:**
  - Title: `Approval Queue`
  - Subtitle: *"Review ranked comment alternatives grouped by video. Approval saves a decision; only an explicit Publish confirmation authorizes a YouTube write."*
- **Video Groups (`GET /api/comments`):**
  - **Group Header:**
    - `title` (or `youtube_video_id`), `channel_name`, `published_at` (IST), `view_count`
    - AI-extracted `context_json.topic` and `context_json.content_style`
    - Video actions: `Like` / `Liked` button (`POST /api/videos/{id}/like`) and `Open video` external link
  - **Comment Draft Cards (sorted by `rank_score` descending):**
    - Badges: `tone` (`funny`, `curious`, `insightful`, `contrarian`, `discussion`, `custom`), `state` (`pending_review`, `approved`, `scheduled`, `publishing`, `posted`, `failed`, `uncertain`, `rejected`)
    - `Score <rank_score>/100 (AI estimate)` + `created_at` (IST)
    - Comment `text` (or inline textarea with `Save edit` / `Cancel` via `PATCH /api/comments/{id}`)
    - State-specific info:
      - `scheduled`: `due_at` (IST) and `posting_identity`
      - `posted`: `posted_at` (IST), `youtube_comment_id`, and nested **Replies (N)** list (`author_display_name`, `published_at`, `text`, `View on YouTube` link with `&lc=...`)
      - `last_error` (if present)
    - Contextual actions:
      - `pending_review`: `Approve` (`POST /api/comments/{id}/approve`)
      - `approved`: `Publish` → opens **Confirm YouTube Publish** panel (video title, posting channel, exact text, `Delay (30–300s)` input, `Confirm & Schedule` via `POST /api/comments/{id}/publish`, `Cancel`)
      - `scheduled`: `Cancel scheduled` (`POST /api/comments/{id}/cancel`)
      - `uncertain`: `Resolve uncertain` → opens **Manual Recovery** panel (`YouTube Comment ID` input, `Record Verified Post`, `Confirmed Not Sent`, `Keep Blocked (Inconclusive)` via `POST /api/comments/{id}/recover`)
      - Unlocked states: `Edit`, `Regenerate` (`POST /api/comments/{id}/regenerate`), `Reject` (`POST /api/comments/{id}/reject`)
  - **Add Custom Comment Bar (per video group):**
    - `Write a custom comment for this video...` input + `Add custom comment` button (`POST /api/comments/custom`)

---

## 5. Reports — `/reports` (`frontend/app/reports/page.tsx`)

- **Header:**
  - Title: `Comment Reports`
  - Subtitle: *"Inspect generated, approved, posted, rejected, and failed comments filtered by channel."*
  - `Check Replies` button (`POST /api/comments/check-replies`) + status banner showing checked/new reply counts
- **Filter Controls (`GET /api/comments/report`):**
  - `Channel` select (`All channels` or specific channel)
  - `State` select (`All states`, `Posted`, `Approved`, `Scheduled`, `Pending review`, `Rejected`, `Failed`, `Uncertain`, `Superseded`)
  - `Period` select (`All time`, `Today (IST)`, `This week (IST)`, `This month (IST)`)
- **Summary Metric Cards:**
  - `Total`, `Posted`, `Approved`, `Rejected`, `Failed / Uncertain`
- **Filtered Comment List:**
  - Badges: `channel_name`, `tone`, `state`, `Score <rank_score>/100 (AI estimate)`
  - External video link (`video_title` / `youtube_video_id`)
  - Comment `text`
  - Metadata line: `Created`, `Approved`, `Posted` (IST), `YouTube ID`
  - `last_error` (if present)
  - Nested **Replies (N)** block (if replies exist): `author_display_name`, `published_at` (IST), `text`, and `View on YouTube` link (`&lc=...`)

---

## 6. Settings — `/settings` (`frontend/app/settings/page.tsx`)

- **Header:**
  - Title: `Settings`
  - Subtitle: *"YouTube publishing connection and appearance preferences."*
- **YouTube Publishing Account Card (`GET /api/settings`):**
  - Status badge: `Connected` / `Disconnected` + connected `posting_channel_name` & `posting_channel_id`
  - When disconnected: `Connect YouTube Account` button (`/api/oauth/youtube/start`)
  - When connected:
    - Publishing switch: `daily_used_count / daily_publish_limit` (Asia/Kolkata) + `Publishing Enabled (Click to Disable)` / `Publishing Disabled (Click to Enable)` (`PATCH /api/settings`)
    - `Reconnect YouTube` button
    - `Disconnect & Cancel Pending` button (`DELETE /api/oauth/youtube`)
- **Automation, Language, Prompt & Polling Panel:**
  - Shared `<AutomationSettingsCard />` (same controls as Dashboard `/`)
- **Appearance Card:**
  - Theme mode buttons: `System`, `Light`, `Dark`
