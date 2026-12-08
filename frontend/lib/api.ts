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
  comment_language: "english" | "hindi" | "hinglish";
  suggested_comment_count: number;
  custom_generation_prompt: string | null;
  default_generation_prompt: string;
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
  subscription: Subscription | null;
  metadata_retry_at: string | null;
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
  last_error: string | null;
  replies?: CommentReplyItem[];
}

export interface CommentReportResponse {
  summary: CommentReportSummary;
  items: CommentReportItem[];
}

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

function getCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie
    .split("; ")
    .find((row) => row.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.split("=").slice(1).join("=")) : null;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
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

  return response.json() as Promise<T>;
}
