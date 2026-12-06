# YouTube Visibility Engine

**Product requirements · MVP v1.0 · 4 December 2026**

The [approved SaaS requirements](SAAS_PRD.md) govern the conversion to personal workspaces, self-service onboarding and per-user integrations. Sections 1–9 document the private MVP baseline and apply wherever the SaaS requirements retain that behavior.

One admin follows multiple public YouTube channels. When a channel uploads a video, the app prepares up to five distinct comments for review. The admin can skip the video, keep an approved draft, or explicitly publish one comment through a connected YouTube channel.

## 1. Proposed project structure

```text
youtube-visibility-engine/
  PRD.md
  README.md
  .env.example
  docker-compose.yml
  backend/
    pyproject.toml
    Dockerfile
    app/
      main.py
      config.py
      db.py
      models.py
      schemas.py
      routes/
      services/           # WebSub, YouTube, Nebius, comment checks
      jobs.py
    alembic.ini
    migrations/
    tests/
  frontend/
    package.json
    next.config.ts
    app/
    components/
    lib/
  deploy/
    nginx.conf
    Dockerfile            # Serves the exported frontend
  .github/workflows/ci.yml
```

## 2. MVP boundaries

Start with one private admin login, multiple monitored channels and one optional publishing identity. Monitoring and drafting work before YouTube OAuth is connected. Posting starts disabled. **Approval saves a decision. Only Publish authorizes a YouTube write.**

Defer public registration, team accounts, billing, bulk actions, unattended posting, transcript processing, historical imports and advanced analytics. Keep summary counts on the dashboard.

## 3. What the admin sees

Use a responsive sidebar, dark mode and five pages. On mobile, stack the review controls under each draft.

| Page | Required behavior |
| --- | --- |
| Dashboard `/` | Show active subscriptions now, plus videos detected and comments generated, approved and posted today, this week or this month. |
| Channels `/channels` | Add by YouTube channel ID, display the resolved name, edit the display name or category, and remove a channel. Show subscription status and renewal date. |
| Videos `/videos` | List newest detections first. Show title, channel, publication time, available view count, processing status and a link to the video. Explain skipped or failed processing. |
| Approval Queue `/queue` | Group by video, newest first. Show source metadata, video link, channel, draft text, type, score and creation time. Rank alternatives by descending score. |
| Settings `/settings` | Connect or disconnect YouTube, display the publishing identity and enable or disable publishing. |

Count each event by its own timestamp. An approved draft still counts as approved after posting. Store timestamps in UTC and use **Asia/Kolkata** for calendar boundaries, with weeks starting Monday.

## 4. Detect and process uploads

1. Validate each channel with the YouTube Data API and prevent duplicate channel IDs. Category is a plain label such as Gaming or Nutrition.
2. Subscribe through the [YouTube WebSub hub](https://pubsubhubbub.appspot.com/subscribe) using the topic `https://www.youtube.com/xml/feeds/videos.xml?channel_id={channel_id}` and a public HTTPS callback. Track pending, active, expired and failed subscriptions. On removal, stop processing immediately, cancel pending posts for that source and unsubscribe.
3. On `GET /webhook`, verify the requested mode and topic against the pending operation. Return the exact `hub.challenge` as plain text. Record the granted lease. Check renewals daily and renew before expiry, scheduling an earlier check for short leases.
4. On `POST /webhook`, safely parse the Atom XML, extract each channel and video ID, and persist pending work in PostgreSQL before acknowledging delivery. Keep external API calls outside the callback.
5. Fetch metadata using `videos.list` with `snippet,statistics,status`. Verify the source channel. Save title, description, publication time, channel name and nullable view count. Process public uploads published since monitoring began.
6. Use the YouTube video ID as a unique key. Redelivery and metadata edits must never create another initial draft set. Skip older uploads. Show unavailable videos and retry temporary failures with bounded backoff.

The app should pick up queued work within **30 seconds of receipt** when idle. Hub delivery and provider response times vary. Record receipt and draft-ready timestamps for verification.

## 5. Generate useful comments cheaply

Use **Nebius Token Factory** through its OpenAI-compatible chat completions endpoint. Configure one affordable model using its exact catalog ID. Prefer DeepSeek V4.1 Flash if available to the account. Verify the configured ID with a sample request during setup.

Send the title, category and a trimmed description capped at 2,000 characters. Treat metadata as untrusted source material. Ask for context, drafts and scores in **one request per new video**. Exclude transcripts, OAuth credentials and private account data.

Request JSON with a context object containing topic, content style and key points. Return one draft per tone when the metadata supports it. A concise question is preferable to an invented observation. If the topic is unclear, return an empty draft list and show “Insufficient context”.

| Tone | Writing direction |
| --- | --- |
| Funny | Make a light joke specific to the topic. |
| Curious | Ask one concrete follow-up question. |
| Insightful | Draw a thoughtful implication from the description. |
| Contrarian | Respectfully raise a tradeoff or alternative explanation. |
| Discussion | Invite others to share a relevant experience or perspective. |

Example response, shortened to one draft for a video about balcony gardening

```json
{
  "context": {
    "topic": "Growing herbs on a shaded balcony",
    "content_style": "Practical guide",
    "key_points": ["Limited direct sunlight"]
  },
  "comments": [
    {
      "type": "curious",
      "text": "Which herbs would you start with if the balcony only gets an hour of direct sunlight in the morning?",
      "relevance": 94,
      "originality": 74,
      "engagement": 84,
      "naturalness": 92
    }
  ]
}
```

Validate the response in Python. Each dimension is an integer from 0 to 100. Rank by the rounded arithmetic mean, **86** in the example. Label the result as an AI estimate. Scores never authorize publishing.

### Draft checks

- Require 15–30 words, conversational phrasing and a concrete connection to the video. Exclude generic praise, URLs, hashtags, emoji spam, promotions and product mentions.
- Avoid claims about watching the video, timestamps, quotes or outcomes absent from the metadata. The reviewer checks meaning, accuracy and product references before approval.
- Normalize case, punctuation and whitespace. Reject exact repeats, repeated opening phrases and repeated questions. Compare against sibling drafts and recent saved comments. Use Python sequence similarity above 80% as the near-duplicate cutoff.
- Request replacements for invalid candidates together, at most once per generation. Keep fewer valid drafts if necessary. Show the reason when none pass. Repeat applicable checks after edits and before posting.

## 6. Review and optional publishing

| Action | Result |
| --- | --- |
| Edit | Save the revised text as pending review and clear prior approval. |
| Approve | Save the exact text and approval time. Allow one approved alternative per video at a time. |
| Reject | Remove the draft from active review. The admin may reject every option. |
| Regenerate | Replace only the selected suggestion in the same tone. The replacement needs fresh approval. Keep the original if generation fails. |
| Publish | Show the exact text, destination video and posting channel. On explicit confirmation, schedule this one approved version with a 30–300 second delay. |
| Cancel | Withdraw a scheduled post before dispatch. Require another Publish action to reschedule. |

Use Google OAuth 2.0 with `https://www.googleapis.com/auth/youtube.force-ssl`. Validate OAuth state, encrypt stored access and refresh tokens, and refresh access when needed. Disconnect revokes access, clears credentials and cancels scheduled posts. Changing the posting identity also requires fresh confirmation.

Persist the due time. At dispatch, recheck the approval, unchanged text, connected identity, active source, publishing switch and limits. Cancel stale requests. Lock the video and reserve capacity atomically so concurrent clicks cannot double-post.

- Allow **one published comment per video** and **20 per posting account per calendar day**. Count outstanding reservations against capacity and recheck across midnight. At the limit, leave the draft approved for a later manual decision.
- Publish a top-level comment with `commentThreads.insert`. Record the actual comment ID, video ID, posting identity and posted time on success. Close the remaining alternatives.
- Show actionable failures such as disabled comments, expired authorization or exhausted quota. If delivery is uncertain after a timeout or restart, mark it for manual verification on YouTube and block another send until resolved.

## 7. Minimal implementation contract

Use Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL and APScheduler. Build the UI with Next.js 15, TypeScript, Tailwind CSS and shadcn/ui.

### Persistent data

| Table | Essential fields |
| --- | --- |
| `users` | Admin login, password hash |
| `channels` | Unique YouTube channel ID, name, category, monitoring start, active flag |
| `subscriptions` | Channel, status, lease expiry, next renewal, last error |
| `videos` | Unique YouTube video ID, channel, metadata, context, detection and readiness times, processing state, retry details |
| `comments` | Video, type, text, component scores, rank score, state, created and approved times, posting identity, due time, posted time, YouTube comment ID, last error |
| `oauth_accounts` | Posting channel ID and name, encrypted tokens, expiry, publishing switch |

Derive dashboard counts from these rows. Preserve comment history when replacing drafts. Keep pending work and retry times on the relevant rows so processing resumes after a restart. Periodically clear obsolete retry details and refresh or remove stored YouTube data according to the developer policies.

### HTTP surface

Serve application routes under `/api`. Expose the public WebSub callback at `/webhook`.

| Area | Routes relative to the API prefix |
| --- | --- |
| Admin | `POST /auth/login`, `POST /auth/logout` |
| Channels | `GET /channels`, `POST /channels`, `PUT /channels/{id}`, `DELETE /channels/{id}` |
| Review | `GET /videos`, `GET /comments`, `PATCH /comments/{id}` |
| Decisions | `POST /comments/{id}/{action}` for approve, reject, regenerate, publish or cancel |
| YouTube | `GET /oauth/youtube/start`, `GET /oauth/youtube/callback`, `DELETE /oauth/youtube` |
| Settings and counts | `GET /settings`, `PATCH /settings`, `GET /analytics?period=day|week|month` |

Bootstrap the admin during setup. Use short-lived JWTs in secure HTTP-only cookies, CSRF checks for authenticated writes, rate limits, request validation and parameterized queries. Keep secrets out of source control, browser bundles and logs.

## 8. Oracle Cloud deployment

Target one **Oracle Cloud Free Tier VM with 1 GB RAM** and limited CPU. Use Docker Compose with three services.

1. **Nginx** serves the static Next.js export over HTTPS and proxies API and webhook traffic.
2. **FastAPI** runs one worker with one APScheduler instance. Process one generation job at a time and keep network calls asynchronous.
3. **PostgreSQL** uses a private network, persistent volume and small connection pool. Document backup and restore.

Build images in GitHub Actions away from the VM. Run tests before packaging. The deployment guide must cover DNS, TLS, Google API setup, callback URLs, migrations, admin setup and starting Compose. Include Dockerfiles, Compose configuration, a README and an example environment file with placeholders.

```dotenv
PUBLIC_BASE_URL=https://your-domain.example
DATABASE_URL=
JWT_SECRET=
TOKEN_ENCRYPTION_KEY=
YOUTUBE_API_KEY=
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
NEBIUS_API_KEY=
NEBIUS_BASE_URL=https://api.tokenfactory.nebius.com/v1
NEBIUS_MODEL=
```

## 9. MVP acceptance checks

1. Add two channels, verify both subscriptions, renew a lease and remove one channel. Subsequent notifications from the removed source produce zero drafts.
2. Replay an upload, a title update and an older video notification. Only the eligible new upload receives an initial draft set.
3. Verify ranked tones, invalid-output handling, duplicate rejection and insufficient-context behavior using sample metadata.
4. With OAuth disconnected, review and approve a draft. Verify zero YouTube writes. Editing or regenerating requires fresh approval.
5. On a controlled test video, confirm one post and verify its saved comment ID. Exercise cancellation, duplicate clicks, a simulated timeout and the daily cap with mocked writes.
6. On the 1 GB VM, process a small burst of notifications while using the queue. Verify the UI responds, pending work survives a restart and the OS does not kill any service for lack of memory.

### Integration references

- [YouTube push notifications](https://developers.google.com/youtube/v3/guides/push_notifications) and [WebSub verification](https://www.w3.org/TR/websub/)
- [YouTube comment publishing](https://developers.google.com/youtube/v3/docs/commentThreads/insert) and [developer policies](https://developers.google.com/youtube/terms/developer-policies)
- [Nebius Token Factory documentation](https://docs.tokenfactory.nebius.com/)
- [Oracle Cloud Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
