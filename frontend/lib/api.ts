export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export interface User {
  id: number;
  username: string;
  workspace_id: number | null;
  can_enroll_email: boolean;
  is_superadmin: boolean;
}

export interface AdminPlatformLimits {
  transcript_enabled: boolean;
  registration_enabled: boolean;
  max_active_accounts: number;
  max_monitored_channels: number;
  workspace_follow_limit: number;
  workspace_daily_generation_limit: number;
  global_daily_generation_limit: number;
  daily_publish_limit: number;
  global_daily_publish_limit: number;
  active_accounts_count: number;
  monitored_channels_count: number;
  global_generation_used_today: number;
  global_publish_used_today: number;
}

export interface AdminUserItem {
  id: number;
  email: string | null;
  username: string | null;
  is_active: boolean;
  is_superadmin: boolean;
  email_verified_at: string | null;
  closed_at: string | null;
  created_at: string;
  workspace_id: number | null;
  active_follows_count: number;
  transcript_enabled_override: boolean | null;
  effective_transcript_enabled: boolean;
  follow_limit_override: number | null;
  effective_follow_limit: number;
  generation_used_today: number;
  daily_generation_limit_override: number | null;
  effective_daily_generation_limit: number;
  publish_used_today: number;
  daily_publish_limit_override: number | null;
  effective_daily_publish_limit: number;
  oauth_connected: boolean;
  telegram_connected: boolean;
  automation_enabled?: boolean;
}

export interface AdminUserCreatedResponse {
  user: AdminUserItem;
  generated_password: string | null;
}

export interface AdminPasswordResetResponse {
  status: string;
  generated_password: string | null;
}

export interface Analytics {
  period: "day" | "week" | "month";
  active_subscriptions: number;
  videos_detected: number;
  comments_generated: number;
  comments_approved: number;
  comments_posted: number;
}

export interface CustomToneItem {
  name: string;
  description: string;
}

export interface PromptIssueItem {
  id: string;
  code: string;
  severity: "error" | "warning";
  title: string;
  message: string;
  suggestions: string[];
  matched_text: string | null;
  start: number | null;
  end: number | null;
  auto_fixable: boolean;
  fix_label: string | null;
}

export interface PromptReviewResponse {
  can_save: boolean;
  summary: string;
  issues: string[];
  items: PromptIssueItem[];
}

export interface PromptAutoFixResponse {
  fixed_prompt: string;
  applied_count: number;
  applied_fixes: Array<{ id: string; code: string; title: string }>;
  review: PromptReviewResponse;
}

export interface PublishingSettings {
  connected: boolean;
  posting_channel_id: string | null;
  posting_channel_name: string | null;
  publishing_enabled: boolean;
  daily_publish_limit: number;
  daily_used_count: number;
  daily_generation_limit?: number;
  daily_generation_used?: number;
  follow_limit?: number;
  active_follows_count?: number;
  reply_polling_enabled: boolean;
  reply_check_interval_seconds: number;
  publish_delay_seconds: number;
  auto_reply_enabled?: boolean;
  auto_like_enabled?: boolean;
  shorts_comments_enabled?: boolean;
  automation_enabled?: boolean;
  comment_language: "english" | "hindi" | "hinglish";
  suggested_comment_count: number;
  custom_generation_prompt: string | null;
  default_generation_prompt: string;
  custom_tones?: CustomToneItem[] | null;
  default_tones?: CustomToneItem[];
}

export interface TelegramSettings {
  status: "unavailable" | "disconnected" | "unpaired" | "pairing" | "verify_chat" | "connected";
  bot_username: string | null;
  pairing_id: string | null;
  pairing_expires_at: string | null;
  chat_id: string | null;
  chat_label: string | null;
  draft_alerts: boolean;
  reply_alerts: boolean;
  last_error: string | null;
}

export interface Subscription {
  status: string;
  lease_expires_at: string | null;
  next_renewal_at: string | null;
  last_error: string | null;
}

export interface Channel {
  id: number;
  youtube_channel_id: string;
  resolved_name: string;
  display_name: string;
  category: string;
  monitoring_started_at: string;
  is_active: boolean;
  custom_generation_prompt?: string | null;
  custom_tones?: CustomToneItem[] | null;
  auto_reply_enabled?: boolean | null;
  shorts_comments_enabled?: boolean | null;
  automation_enabled?: boolean | null;
  subscription: Subscription | null;
  metadata_retry_at: string | null;
}

export interface BulkChannelRowResult {
  row_number: number;
  input_identifier: string;
  status: "added" | "skipped" | "failed";
  reason: string | null;
  channel: Channel | null;
}

export interface BulkChannelUploadResponse {
  total_rows: number;
  added_count: number;
  skipped_count: number;
  failed_count: number;
  results: BulkChannelRowResult[];
}

export interface VideoItem {
  id: number;
  youtube_video_id: string;
  channel_id: number;
  youtube_channel_id: string;
  channel_name: string;
  video_url: string;
  title: string | null;
  description: string | null;
  channel_title: string | null;
  published_at: string | null;
  view_count: number | null;
  is_short?: boolean;
  detected_at: string;
  ready_at: string | null;
  processing_state: string;
  status_reason: string | null;
  retry_count: number;
  next_retry_at: string | null;
  last_error: string | null;
}

export interface CommentReplyItem {
  id: number;
  comment_id: number;
  youtube_reply_id: string;
  author_display_name: string;
  author_channel_id: string | null;
  text: string;
  published_at: string | null;
  created_at: string;
}

export interface CommentItem {
  id: number;
  video_id: number;
  tone: string;
  text: string;
  relevance_score: number;
  originality_score: number;
  engagement_score: number;
  naturalness_score: number;
  rank_score: number;
  state: string;
  is_initial: boolean;
  created_at: string;
  approved_at: string | null;
  posting_identity: string | null;
  posting_channel_id: string | null;
  due_at: string | null;
  posted_at: string | null;
  youtube_comment_id: string | null;
  last_error: string | null;
  replies?: CommentReplyItem[];
}

export interface CommentGroup {
  video_id: number;
  youtube_video_id: string;
  video_url: string;
  title: string | null;
  description: string | null;
  channel_id: number;
  youtube_channel_id: string;
  channel_name: string;
  published_at: string | null;
  view_count: number | null;
  is_short?: boolean;
  detected_at: string;
  ready_at: string | null;
  processing_state: string;
  context_json: {
    topic?: string;
    content_style?: string;
    key_points?: string[];
  } | null;
  comments: CommentItem[];
}

export interface CommentReportSummary {
  total: number;
  pending_review: number;
  approved: number;
  scheduled: number;
  posted: number;
  rejected: number;
  failed: number;
  uncertain: number;
}

export interface CommentReportItem {
  id: number;
  video_id: number;
  youtube_video_id: string;
  video_title: string | null;
  video_url: string;
  channel_id: number;
  channel_name: string;
  tone: string;
  text: string;
  rank_score: number;
  state: string;
  created_at: string;
  approved_at: string | null;
  posted_at: string | null;
  youtube_comment_id: string | null;
  posting_channel_id?: string | null;
  last_error: string | null;
  replies?: CommentReplyItem[];
}

export interface CommentReportResponse {
  summary: CommentReportSummary;
  items: CommentReportItem[];
}

export interface InboxThreadReplyItem {
  youtube_reply_id: string;
  author_display_name: string;
  author_channel_id: string | null;
  text: string;
  published_at: string | null;
}

export interface InboxReplyDraft {
  id: number;
  inbox_comment_id: number;
  tone: string;
  text: string;
  quality_score: number;
  state: string;
  is_initial: boolean;
  approved_at: string | null;
  posted_at: string | null;
  posting_channel_id: string | null;
  posting_identity: string | null;
  youtube_reply_id: string | null;
  last_error: string | null;
  created_at: string;
}

export interface InboxCommentItem {
  id: number;
  posting_channel_id: string;
  youtube_comment_id: string;
  youtube_video_id: string;
  video_title: string | null;
  video_url: string;
  video_published_at: string | null;
  video_view_count: number | null;
  video_comment_count: number | null;
  video_duration: string | null;
  author_display_name: string;
  author_channel_id: string | null;
  text: string;
  like_count: number;
  total_reply_count: number;
  thread_replies: InboxThreadReplyItem[];
  published_at: string | null;
  intent: string;
  status: string;
  drafts: InboxReplyDraft[];
  created_at: string;
}

export interface InboxVideoFilterItem {
  youtube_video_id: string;
  video_title: string | null;
  comment_count: number;
}

export interface InboxChannelStatus {
  connected: boolean;
  posting_channel_id: string | null;
  posting_channel_name: string | null;
  publishing_enabled: boolean;
  daily_publish_limit: number;
  daily_used_count: number;
}

export interface InboxSummary {
  total: number;
  unreplied_count: number;
  needs_reply: number;
  draft_ready: number;
  approved: number;
  replied: number;
  ignored: number;
}

export interface InboxListResponse {
  summary: InboxSummary;
  channel: InboxChannelStatus;
  videos: InboxVideoFilterItem[];
  items: InboxCommentItem[];
}

export interface InboxSyncResponse {
  synced_comments: number;
  new_comments: number;
  updated_comments: number;
}

export interface InboxPublishPreview {
  confirmation: string;
  inbox_comment_id: number;
  draft_id: number | null;
  text: string;
  author_display_name: string;
  youtube_video_id: string;
  video_title: string | null;
  posting_channel_id: string;
  posting_channel_name: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const NON_REFRESHABLE_AUTH_PREFIXES = [
  "/api/auth/login",
  "/api/auth/refresh",
  "/api/auth/logout",
  "/api/auth/register",
  "/api/auth/password/",
  "/api/auth/close",
  "/api/auth/notices",
];

export const SESSION_UPDATED_EVENT = "yve:session-updated";
export const SESSION_EXPIRED_EVENT = "yve:session-expired";
export const INBOX_UPDATED_EVENT = "yve:inbox-updated";

export function notifyInboxUpdated(unrepliedCount?: number): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent(INBOX_UPDATED_EVENT, { detail: { unrepliedCount } }),
    );
  }
}

let sessionExpiresAtMs: number | null = null;
let sessionLifetimeMs: number | null = null;
let inFlightRefresh: Promise<boolean> | null = null;

function dispatchSessionEvent(name: string): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(name));
  }
}

function recordSessionExpiry(expiresInSeconds: number | null, isFullLifetime = false): void {
  if (
    typeof expiresInSeconds !== "number" ||
    !Number.isFinite(expiresInSeconds) ||
    expiresInSeconds <= 0
  ) {
    return;
  }
  const ms = expiresInSeconds * 1000;
  sessionExpiresAtMs = Date.now() + ms;
  if (isFullLifetime || sessionLifetimeMs === null) {
    sessionLifetimeMs = ms;
  }
  dispatchSessionEvent(SESSION_UPDATED_EVENT);
}

function clearTrackedSession({ notifyExpired = false }: { notifyExpired?: boolean } = {}): void {
  sessionExpiresAtMs = null;
  sessionLifetimeMs = null;
  if (notifyExpired) {
    dispatchSessionEvent(SESSION_EXPIRED_EVENT);
  }
}

export function getSessionRenewalAtMs(): number | null {
  if (sessionExpiresAtMs === null) return null;
  const baseMs = sessionLifetimeMs ?? Math.max(0, sessionExpiresAtMs - Date.now());
  const leadMs = Math.min(15 * 60_000, Math.max(5_000, Math.floor(baseMs * 0.25)));
  return sessionExpiresAtMs - leadMs;
}

function getCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie
    .split("; ")
    .find((row) => row.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.split("=").slice(1).join("=")) : null;
}

function shouldAutoRefresh(path: string): boolean {
  return !NON_REFRESHABLE_AUTH_PREFIXES.some((prefix) => path.startsWith(prefix));
}

export async function refreshSession(): Promise<boolean> {
  if (inFlightRefresh) return inFlightRefresh;

  const csrf = getCookie("yve_csrf_token");
  if (!csrf) return false;

  inFlightRefresh = (async () => {
    try {
      const res = await fetch(`${API_BASE}/api/auth/refresh`, {
        method: "POST",
        headers: { "X-CSRF-Token": csrf },
        credentials: "include",
      });
      if (res.ok) {
        try {
          const data = (await res.json()) as { expires_in?: number };
          recordSessionExpiry(data?.expires_in ?? null, true);
        } catch {
          // ignore body parse failure; cookies were still rotated
        }
        return true;
      }
      if (res.status === 401 || res.status === 403) {
        clearTrackedSession({ notifyExpired: true });
      }
      return false;
    } catch {
      return false;
    }
  })().finally(() => {
    inFlightRefresh = null;
  });

  return inFlightRefresh;
}

export async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  _retried = false,
): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCookie("yve_csrf_token");
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    method,
    headers,
    credentials: "include",
  });

  if (response.status === 401 && !_retried && shouldAutoRefresh(path)) {
    const refreshed = await refreshSession();
    if (refreshed) {
      return apiFetch<T>(path, init, true);
    }
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") {
        detail = data.detail;
      } else if (Array.isArray(data?.detail) && data.detail.length > 0) {
        detail = data.detail
          .map((item: { loc?: unknown[]; msg?: string }) => {
            const field = Array.isArray(item.loc)
              ? item.loc.slice(1).join(".")
              : "";
            return field && item.msg
              ? `${field}: ${item.msg}`
              : item.msg || "";
          })
          .filter(Boolean)
          .join("; ");
      }
    } catch {
      // keep default detail
    }
    throw new ApiError(response.status, detail);
  }

  if (path.startsWith("/api/auth/me")) {
    const expiresHeader = response.headers.get("X-Session-Expires-In");
    if (expiresHeader !== null) {
      recordSessionExpiry(Number(expiresHeader));
    }
  } else if (path.startsWith("/api/auth/logout") || path.startsWith("/api/auth/close")) {
    clearTrackedSession();
  }

  const data = (await response.json()) as T & { expires_in?: number };
  if (path.startsWith("/api/auth/login") && typeof data?.expires_in === "number") {
    recordSessionExpiry(data.expires_in, true);
  }
  return data;
}

export async function fetchSampleChannelsCsv(_retried = false): Promise<string> {
  const response = await fetch(`${API_BASE}/api/channels/sample-csv`, {
    method: "GET",
    credentials: "include",
  });
  if (response.status === 401 && !_retried) {
    const refreshed = await refreshSession();
    if (refreshed) {
      return fetchSampleChannelsCsv(true);
    }
  }
  if (!response.ok) {
    throw new ApiError(response.status, `Failed to download sample CSV (${response.status})`);
  }
  return response.text();
}
