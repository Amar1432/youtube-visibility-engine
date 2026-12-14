"use client";

import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Inbox as InboxIcon,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  ThumbsUp,
  X,
} from "lucide-react";
import {
  apiFetch,
  InboxChannelStatus,
  InboxCommentItem,
  InboxListResponse,
  InboxPublishPreview,
  InboxReplyDraft,
  InboxSummary,
  InboxSyncResponse,
  InboxVideoFilterItem,
  notifyInboxUpdated,
} from "@/lib/api";
import { Badge, Button, buttonVariants, Card, Input, Select, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast-provider";
import { cn, formatKolkataDateTime } from "@/lib/utils";

type StatusFilter =
  | "all"
  | "needs_reply"
  | "needs_draft"
  | "draft_ready"
  | "approved"
  | "replied"
  | "ignored";

type IntentFilter = "all" | "question" | "feedback" | "praise" | "discussion";
type SortOrder = "newest" | "oldest" | "likes";
type ReplyTone = "helpful" | "concise" | "technical";

const EMPTY_SUMMARY: InboxSummary = {
  total: 0,
  unreplied_count: 0,
  needs_reply: 0,
  draft_ready: 0,
  approved: 0,
  replied: 0,
  ignored: 0,
};

const EMPTY_CHANNEL: InboxChannelStatus = {
  connected: false,
  posting_channel_id: null,
  posting_channel_name: null,
  publishing_enabled: false,
  daily_publish_limit: 20,
  daily_used_count: 0,
};

function getInitials(name: string): string {
  const cleaned = name.replace(/^@/, "").trim();
  if (!cleaned) return "YV";
  const parts = cleaned.split(/[\s_.-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "recently";
  const date = new Date(iso);
  const diffSec = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
  if (Number.isNaN(diffSec)) return "recently";
  if (diffSec < 60) return "just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return formatKolkataDateTime(iso);
}

function formatIntentLabel(intent: string): string {
  switch (intent) {
    case "question":
      return "Question";
    case "feedback":
      return "Feedback";
    case "praise":
      return "Praise";
    case "discussion":
      return "Discussion";
    default:
      return intent;
  }
}

function intentBadgeClass(intent: string): string {
  switch (intent) {
    case "question":
      return "border-sky-500/35 bg-sky-500/15 text-sky-700 dark:text-sky-300";
    case "praise":
      return "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
    case "feedback":
      return "border-border bg-surface-muted text-foreground";
    default:
      return "border-indigo-500/30 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300";
  }
}

function formatCommentStatusLabel(statusValue: string): string {
  switch (statusValue) {
    case "draft_ready":
      return "Draft Ready";
    case "approved":
      return "Approved";
    case "needs_reply":
      return "Needs Draft";
    case "replied":
      return "Replied";
    case "ignored":
      return "Ignored";
    default:
      return statusValue;
  }
}

function statusBadgeTone(statusValue: string) {
  if (statusValue === "approved") return "success" as const;
  if (statusValue === "draft_ready") return "warning" as const;
  return "neutral" as const;
}

function rowBorderAccent(statusValue: string): string {
  if (statusValue === "approved") return "border-l-emerald-500";
  if (statusValue === "draft_ready" || statusValue === "needs_reply") return "border-l-amber-500";
  return "border-l-border";
}

function formatDraftStateLabel(state: string): string {
  switch (state) {
    case "approved":
      return "Approved";
    case "pending_review":
      return "Pending Review";
    case "posted":
      return "Posted";
    case "failed":
      return "Failed";
    default:
      return state;
  }
}

function formatToneLabel(tone: string): string {
  if (!tone) return "Helpful";
  return tone.charAt(0).toUpperCase() + tone.slice(1).toLowerCase();
}

function draftContainerClass(state: string): string {
  if (state === "approved" || state === "posted") {
    return "border-emerald-500/30 border-l-emerald-500 bg-emerald-500/[0.05]";
  }
  if (state === "pending_review") {
    return "border-amber-500/30 border-l-amber-500 bg-amber-500/[0.04]";
  }
  if (state === "failed") {
    return "border-red-500/35 border-l-red-500 bg-red-500/[0.05]";
  }
  return "border-border border-l-border bg-surface-muted/40";
}

export default function InboxPage() {
  const toast = useToast();
  const [summary, setSummary] = useState<InboxSummary>(EMPTY_SUMMARY);
  const [channel, setChannel] = useState<InboxChannelStatus>(EMPTY_CHANNEL);
  const [videos, setVideos] = useState<InboxVideoFilterItem[]>([]);
  const [items, setItems] = useState<InboxCommentItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const [videoFilter, setVideoFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [intentFilter, setIntentFilter] = useState<IntentFilter>("all");
  const [sortOrder, setSortOrder] = useState<SortOrder>("newest");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [debouncedQuery, setDebouncedQuery] = useState<string>("");

  const [loading, setLoading] = useState<boolean>(true);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [generatingCommentId, setGeneratingCommentId] = useState<number | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [selectedTone, setSelectedTone] = useState<ReplyTone>("helpful");
  const [threadExpanded, setThreadExpanded] = useState<boolean>(false);
  const [thumbFailed, setThumbFailed] = useState<boolean>(false);

  const [editingDraftId, setEditingDraftId] = useState<number | null>(null);
  const [editDraftText, setEditDraftText] = useState<string>("");
  const [customTexts, setCustomTexts] = useState<Record<number, string>>({});
  const [confirmIgnoreAll, setConfirmIgnoreAll] = useState<boolean>(false);

  const [publishPreview, setPublishPreview] = useState<InboxPublishPreview | null>(null);
  const [publishingReply, setPublishingReply] = useState<boolean>(false);
  const [mobileStudioOpen, setMobileStudioOpen] = useState<boolean>(false);
  const confirmDialogRef = useRef<HTMLDialogElement | null>(null);
  const lastRowRef = useRef<HTMLButtonElement | null>(null);
  const studioBackBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchQuery.trim());
    }, 220);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const loadInbox = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (videoFilter !== "all") params.set("video_id", videoFilter);
      if (statusFilter !== "all") params.set("status", statusFilter);
      if (intentFilter !== "all") params.set("intent", intentFilter);
      if (debouncedQuery) params.set("q", debouncedQuery);
      params.set("sort", sortOrder);

      const data = await apiFetch<InboxListResponse>(`/api/inbox?${params.toString()}`);
      setSummary(data.summary);
      setChannel(data.channel);
      setVideos(data.videos);
      setItems(data.items);
      notifyInboxUpdated(data.summary.unreplied_count);
      setSelectedId((prev) => {
        if (prev !== null && data.items.some((item) => item.id === prev)) {
          return prev;
        }
        return data.items[0]?.id ?? null;
      });
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load Comment Inbox");
    } finally {
      setLoading(false);
    }
  }, [videoFilter, statusFilter, intentFilter, debouncedQuery, sortOrder]);

  useEffect(() => {
    loadInbox();
  }, [loadInbox]);

  const selectedComment = useMemo(
    () => items.find((item) => item.id === selectedId) ?? items[0] ?? null,
    [items, selectedId],
  );

  useEffect(() => {
    setThreadExpanded(false);
    setThumbFailed(false);
    setEditingDraftId(null);
    setEditDraftText("");
  }, [selectedComment?.id]);

  useEffect(() => {
    const dialog = confirmDialogRef.current;
    if (!dialog) return;
    if (publishPreview) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [publishPreview]);

  useEffect(() => {
    if (!mobileStudioOpen) return;
    const isMobileViewport = () => window.matchMedia("(max-width: 1023px)").matches;
    if (isMobileViewport()) {
      document.body.classList.add("overflow-hidden");
      studioBackBtnRef.current?.focus();
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !publishPreview && isMobileViewport()) {
        setMobileStudioOpen(false);
        lastRowRef.current?.focus();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      document.body.classList.remove("overflow-hidden");
    };
  }, [mobileStudioOpen, publishPreview]);

  function handleSelectComment(commentId: number, rowEl: HTMLButtonElement | null) {
    lastRowRef.current = rowEl;
    setSelectedId(commentId);
    if (typeof window !== "undefined" && window.matchMedia("(max-width: 1023px)").matches) {
      setMobileStudioOpen(true);
    }
  }

  function handleCloseMobileStudio() {
    setMobileStudioOpen(false);
    lastRowRef.current?.focus();
  }

  function replaceCommentInList(updated: InboxCommentItem) {
    setItems((prev) => {
      const next = prev.map((item) => (item.id === updated.id ? updated : item));
      return next;
    });
  }

  async function refreshSummaryAndSelection(updated?: InboxCommentItem) {
    if (updated) {
      replaceCommentInList(updated);
    }
    await loadInbox();
  }

  async function handleSyncComments() {
    setSyncing(true);
    setError(null);
    setNotice(null);
    try {
      const res = await toast.track(
        apiFetch<InboxSyncResponse>("/api/inbox/sync", { method: "POST" }),
        {
          pending: "Syncing YouTube comments...",
          success: (r) =>
            `Synced ${r.synced_comments} viewer comments (${r.new_comments} new, ${r.updated_comments} updated).`,
          error: (err) =>
            err instanceof Error ? err.message : "Failed to sync YouTube comments",
        },
      );
      setNotice(
        `Synced ${res.synced_comments} viewer comments (${res.new_comments} new, ${res.updated_comments} updated).`,
      );
      await loadInbox();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to sync YouTube comments");
    } finally {
      setSyncing(false);
    }
  }

  async function handleMarkAllIgnored() {
    setBusyKey("ignore-all");
    setError(null);
    setNotice(null);
    try {
      const res = await toast.track(
        apiFetch<{ ignored_count: number }>("/api/inbox/mark-all-ignored", {
          method: "POST",
          body: JSON.stringify({
            video_id: videoFilter === "all" ? null : videoFilter,
            intent: intentFilter === "all" ? null : intentFilter,
            q: debouncedQuery || null,
          }),
        }),
        {
          pending: "Marking open comments as ignored...",
          success: (r) =>
            `Marked ${r.ignored_count} open comment${r.ignored_count === 1 ? "" : "s"} as ignored.`,
          error: (err) =>
            err instanceof Error ? err.message : "Failed to ignore open comments",
        },
      );
      setConfirmIgnoreAll(false);
      setNotice(`Marked ${res.ignored_count} open comment${res.ignored_count === 1 ? "" : "s"} as ignored.`);
      await loadInbox();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to ignore open comments");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleToggleIgnore(comment: InboxCommentItem) {
    const ignored = comment.status !== "ignored";
    setBusyKey(`ignore-${comment.id}`);
    setError(null);
    setNotice(null);
    try {
      const updated = await toast.track(
        apiFetch<InboxCommentItem>(`/api/inbox/comments/${comment.id}/ignore`, {
          method: "POST",
          body: JSON.stringify({ ignored }),
        }),
        {
          pending: ignored ? "Ignoring comment..." : "Restoring comment...",
          success: ignored ? "Comment marked as ignored." : "Comment restored to inbox.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to update comment status",
        },
      );
      await refreshSummaryAndSelection(updated);
      setNotice(ignored ? "Comment marked as ignored." : "Comment restored to inbox.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update comment status");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleGenerateDrafts(commentId: number) {
    setGeneratingCommentId(commentId);
    setError(null);
    setNotice(null);
    try {
      const updated = await toast.track(
        apiFetch<InboxCommentItem>(`/api/inbox/comments/${commentId}/generate-drafts`, {
          method: "POST",
          body: JSON.stringify({ tone: selectedTone }),
        }),
        {
          pending: "Generating AI reply drafts...",
          success: "Generated new AI reply alternatives.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to generate reply drafts",
        },
      );
      await refreshSummaryAndSelection(updated);
      setNotice("Generated new AI reply alternatives.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate reply drafts");
    } finally {
      setGeneratingCommentId(null);
    }
  }

  async function handleDraftAction(
    draft: InboxReplyDraft,
    action: "approve" | "regenerate" | "reject",
  ) {
    setBusyKey(`draft-${draft.id}-${action}`);
    setError(null);
    setNotice(null);
    const msgMap = {
      approve: {
        pending: "Approving reply draft...",
        success: "Reply draft approved. Confirm Publish when ready.",
      },
      regenerate: {
        pending: "Regenerating reply draft...",
        success: "Regenerated reply draft.",
      },
      reject: {
        pending: "Rejecting reply draft...",
        success: "Reply draft rejected.",
      },
    };
    try {
      const updated = await toast.track(
        apiFetch<InboxCommentItem>(`/api/inbox/drafts/${draft.id}/${action}`, {
          method: "POST",
        }),
        {
          pending: msgMap[action].pending,
          success: msgMap[action].success,
          error: (err) =>
            err instanceof Error ? err.message : `Failed to ${action} draft`,
        },
      );
      await refreshSummaryAndSelection(updated);
      setNotice(msgMap[action].success);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to ${action} draft`);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleSaveEditDraft(draftId: number) {
    const clean = editDraftText.trim();
    if (!clean) return;
    setBusyKey(`draft-${draftId}-edit`);
    setError(null);
    setNotice(null);
    try {
      const updated = await toast.track(
        apiFetch<InboxCommentItem>(`/api/inbox/drafts/${draftId}`, {
          method: "PATCH",
          body: JSON.stringify({ text: clean }),
        }),
        {
          pending: "Saving draft edit...",
          success: "Draft edit saved for review.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to save draft edit",
        },
      );
      setEditingDraftId(null);
      setEditDraftText("");
      await refreshSummaryAndSelection(updated);
      setNotice("Draft edit saved for review.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save draft edit");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleSaveCustomDraft(commentId: number) {
    const clean = (customTexts[commentId] ?? "").trim();
    if (!clean) return;
    setBusyKey(`custom-${commentId}`);
    setError(null);
    setNotice(null);
    try {
      const updated = await toast.track(
        apiFetch<InboxCommentItem>(`/api/inbox/comments/${commentId}/custom-draft`, {
          method: "POST",
          body: JSON.stringify({ text: clean }),
        }),
        {
          pending: "Saving custom reply draft...",
          success: "Custom reply saved as an approved draft.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to save custom draft",
        },
      );
      setCustomTexts((prev) => ({ ...prev, [commentId]: "" }));
      await refreshSummaryAndSelection(updated);
      setNotice("Custom reply saved as an approved draft.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save custom draft");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleOpenPublishPreview(
    commentId: number,
    options: { draftId?: number; text?: string },
  ) {
    setBusyKey(
      options.draftId ? `preview-${options.draftId}` : `preview-custom-${commentId}`,
    );
    setError(null);
    setNotice(null);
    try {
      const params = new URLSearchParams();
      if (options.draftId !== undefined) {
        params.set("draft_id", String(options.draftId));
      } else if (options.text) {
        params.set("text", options.text.trim());
      }
      const preview = await toast.track(
        apiFetch<InboxPublishPreview>(
          `/api/inbox/comments/${commentId}/publish-preview?${params.toString()}`,
        ),
        {
          pending: "Preparing publish preview...",
          success: "Reply publish preview ready.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to prepare publish confirmation",
        },
      );
      setPublishPreview(preview);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to prepare publish confirmation");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleConfirmPublish() {
    if (!publishPreview || publishingReply) return;
    setPublishingReply(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await toast.track(
        apiFetch<InboxCommentItem>(
          `/api/inbox/comments/${publishPreview.inbox_comment_id}/publish-reply`,
          {
            method: "POST",
            body: JSON.stringify({
              draft_id: publishPreview.draft_id,
              text: publishPreview.draft_id === null ? publishPreview.text : null,
              confirmation: publishPreview.confirmation,
            }),
          },
        ),
        {
          pending: "Publishing reply to YouTube...",
          success: "Reply published to YouTube.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to publish reply",
        },
      );
      if (publishPreview.draft_id === null) {
        setCustomTexts((prev) => ({ ...prev, [publishPreview.inbox_comment_id]: "" }));
      }
      setPublishPreview(null);
      await refreshSummaryAndSelection(updated);
      setNotice("Reply published to YouTube.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to publish reply");
    } finally {
      setPublishingReply(false);
    }
  }

  const canPublish = channel.connected && channel.publishing_enabled;
  const customDraftValue = selectedComment ? (customTexts[selectedComment.id] ?? "") : "";
  const totalCommentCount = videos.reduce((acc, v) => acc + v.comment_count, 0);

  return (
    <div className="space-y-4">
      <header className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 id="inbox-heading" className="text-xl font-semibold tracking-tight">
              Comment Inbox
            </h1>
            <Badge tone="warning" role="status" className="rounded-full px-2.5">
              {summary.unreplied_count} unreplied
            </Badge>
          </div>
          <p className="max-w-3xl text-sm text-muted">
            Review viewer comments on your own videos and draft AI replies. Only an explicit Publish
            confirmation posts a reply to YouTube.
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {channel.connected ? (
            <span className="inline-flex h-8 items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 text-xs font-medium text-emerald-700 dark:text-emerald-300">
              <span className="size-1.5 shrink-0 rounded-full bg-emerald-500" aria-hidden="true" />
              <span>Channel: {channel.posting_channel_name || "Connected"}</span>
            </span>
          ) : (
            <Link
              href="/settings"
              className="inline-flex h-8 items-center gap-1.5 rounded-full border border-border bg-surface-muted px-3 text-xs font-medium text-muted hover:text-foreground"
            >
              <span className="size-1.5 shrink-0 rounded-full bg-zinc-400" aria-hidden="true" />
              <span>Connect channel in Settings</span>
            </Link>
          )}

          <span className="inline-flex h-8 items-center rounded-full border border-border bg-surface-muted px-3 text-xs font-medium text-muted tabular-nums">
            Daily Limit: {channel.daily_used_count}/{channel.daily_publish_limit}
          </span>

          <Button
            type="button"
            variant="outline"
            size="default"
            onClick={handleSyncComments}
            disabled={syncing || !channel.connected}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", syncing && "animate-spin")} aria-hidden="true" />
            <span>{syncing ? "Syncing..." : "Sync Comments"}</span>
          </Button>
        </div>
      </header>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300"
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300"
        >
          {notice}
        </div>
      )}

      <Card className="flex flex-col gap-2 p-2.5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          <Select
            aria-label="Filter by video"
            value={videoFilter}
            onChange={(e) => setVideoFilter(e.target.value)}
            className="w-full sm:w-auto sm:min-w-[190px] sm:max-w-[260px]"
          >
            <option value="all">
              My videos: All videos ({videos.length})
            </option>
            {videos.map((v) => (
              <option key={v.youtube_video_id} value={v.youtube_video_id}>
                {(v.video_title || v.youtube_video_id).slice(0, 48)} ({v.comment_count})
              </option>
            ))}
          </Select>

          <div className="relative w-full min-w-0 sm:w-auto sm:min-w-[200px] sm:max-w-xs sm:flex-1">
            <label htmlFor="search-comments-input" className="sr-only">
              Search viewer comments or authors
            </label>
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
            />
            <Input
              id="search-comments-input"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search viewer comments or authors..."
              className="pl-8"
            />
          </div>

          <Select
            aria-label="Filter by reply status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
            className="w-full sm:w-auto sm:min-w-[160px]"
          >
            <option value="all">Status: All ({summary.total})</option>
            <option value="needs_reply">Status: Needs reply ({summary.unreplied_count})</option>
            <option value="needs_draft">Needs draft ({summary.needs_reply})</option>
            <option value="draft_ready">Draft ready ({summary.draft_ready})</option>
            <option value="approved">Approved ({summary.approved})</option>
            <option value="replied">Replied ({summary.replied})</option>
            <option value="ignored">Ignored ({summary.ignored})</option>
          </Select>

          <Select
            aria-label="Filter by comment intent"
            value={intentFilter}
            onChange={(e) => setIntentFilter(e.target.value as IntentFilter)}
            className="w-full sm:w-auto sm:min-w-[140px]"
          >
            <option value="all">Intent: All</option>
            <option value="question">Question</option>
            <option value="feedback">Feedback</option>
            <option value="praise">Praise</option>
            <option value="discussion">Discussion</option>
          </Select>
        </div>

        <div className="flex shrink-0 items-center justify-end gap-1.5">
          {confirmIgnoreAll ? (
            <>
              <Button
                type="button"
                size="default"
                variant="outline"
                onClick={() => setConfirmIgnoreAll(false)}
                disabled={busyKey === "ignore-all"}
              >
                Cancel
              </Button>
              <Button
                type="button"
                size="default"
                variant="danger"
                onClick={handleMarkAllIgnored}
                disabled={busyKey === "ignore-all"}
              >
                {busyKey === "ignore-all" ? "Ignoring..." : "Confirm Ignore All"}
              </Button>
            </>
          ) : (
            <Button
              type="button"
              variant="outline"
              size="default"
              className="w-full sm:w-auto"
              onClick={() => setConfirmIgnoreAll(true)}
              disabled={summary.unreplied_count === 0}
            >
              Mark all ignored
            </Button>
          )}
        </div>
      </Card>

      {loading && items.length === 0 ? (
        <Card className="p-8 text-center text-sm text-muted">Loading Comment Inbox...</Card>
      ) : items.length === 0 ? (
        <Card className="flex flex-col items-center justify-center gap-3 p-10 text-center">
          <div className="flex size-10 items-center justify-center rounded-full border border-border bg-surface-muted text-muted">
            <InboxIcon className="h-5 w-5" aria-hidden="true" />
          </div>
          <div className="space-y-1">
            <h2 className="text-sm font-semibold">
              {totalCommentCount === 0 ? "No viewer comments synced yet" : "No matching comments"}
            </h2>
            <p className="max-w-md text-xs text-muted">
              {channel.connected
                ? totalCommentCount === 0
                  ? `Click Sync Comments to pull recent viewer comments from ${channel.posting_channel_name || "your channel"}.`
                  : "Adjust the video, search, status, or intent filters above."
                : "Connect your YouTube channel in Settings first, then sync viewer comments to draft AI replies."}
            </p>
          </div>
          {channel.connected ? (
            totalCommentCount === 0 && (
              <Button type="button" onClick={handleSyncComments} disabled={syncing}>
                <RefreshCw className={cn("h-3.5 w-3.5", syncing && "animate-spin")} />
                {syncing ? "Syncing..." : "Sync Comments"}
              </Button>
            )
          ) : (
            <Link
              href="/settings"
              className="inline-flex h-8 items-center rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary/90"
            >
              Open Settings
            </Link>
          )}
        </Card>
      ) : (
        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[38fr_62fr]">
          {/* LEFT PANE — Incoming Comments */}
          <Card className="overflow-hidden">
            <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold">Incoming Comments</h2>
              <Select
                aria-label="Sort incoming comments"
                value={sortOrder}
                onChange={(e) => setSortOrder(e.target.value as SortOrder)}
                className="w-auto min-w-[130px]"
              >
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
                <option value="likes">Most liked</option>
              </Select>
            </div>

            <div className="divide-y divide-border">
              {items.map((comment) => {
                const isSelected = selectedComment?.id === comment.id;
                const isSubdued =
                  comment.status === "replied" || comment.status === "ignored";
                return (
                  <button
                    key={comment.id}
                    type="button"
                    aria-pressed={isSelected}
                    onClick={(e) => handleSelectComment(comment.id, e.currentTarget)}
                    className={cn(
                      "flex w-full cursor-pointer flex-col gap-1.5 border-l-[3px] p-3.5 text-left transition-colors focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
                      rowBorderAccent(comment.status),
                      isSelected
                        ? "bg-surface-muted/90"
                        : isSubdued
                          ? "bg-surface/60 hover:bg-surface-muted/60"
                          : "hover:bg-surface-muted/50",
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          aria-hidden="true"
                          className="inline-flex size-6 shrink-0 items-center justify-center rounded-full border border-border bg-surface-muted text-[11px] font-medium"
                        >
                          {getInitials(comment.author_display_name)}
                        </span>
                        <span
                          className={cn(
                            "truncate text-xs font-semibold",
                            isSubdued && !isSelected && "text-muted",
                          )}
                        >
                          {comment.author_display_name}
                        </span>
                        <span className="font-mono text-[11px] whitespace-nowrap text-muted tabular-nums">
                          {formatRelativeTime(comment.published_at)}
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <Badge className={cn("rounded-full px-2", intentBadgeClass(comment.intent))}>
                          {formatIntentLabel(comment.intent)}
                        </Badge>
                        <Badge
                          tone={statusBadgeTone(comment.status)}
                          className="rounded-full px-2"
                        >
                          {formatCommentStatusLabel(comment.status)}
                        </Badge>
                      </div>
                    </div>

                    <p
                      className={cn(
                        "line-clamp-2 text-[13px] leading-snug",
                        isSelected ? "text-foreground" : "text-muted",
                      )}
                    >
                      {comment.text}
                    </p>

                    <span className="truncate text-[11px] text-muted">
                      {comment.video_title || comment.youtube_video_id}
                    </span>
                  </button>
                );
              })}
            </div>
          </Card>

          {/* RIGHT PANE — Selected Comment Thread & AI Reply Studio (Desktop split / Mobile modal) */}
          {selectedComment && (
            <div
              id="reply-studio-pane"
              role={mobileStudioOpen ? "dialog" : undefined}
              aria-modal={mobileStudioOpen ? true : undefined}
              aria-labelledby={mobileStudioOpen ? "studio-comment-author" : undefined}
              className={cn(
                "flex-col gap-4 bg-surface text-foreground lg:flex lg:rounded-lg lg:border lg:border-border lg:p-4 lg:shadow-xs",
                mobileStudioOpen
                  ? "fixed inset-0 z-50 flex overflow-y-auto p-4 pb-6 lg:static lg:z-auto lg:overflow-visible"
                  : "hidden lg:flex",
              )}
            >
              {/* Mobile Modal Top Bar (hidden on lg+) */}
              <div className="flex items-center justify-between gap-2 border-b border-border pb-3 lg:hidden">
                <button
                  ref={studioBackBtnRef}
                  type="button"
                  onClick={handleCloseMobileStudio}
                  className={buttonVariants({ variant: "outline", size: "default" })}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  <span>Back to comments</span>
                </button>
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  aria-label="Close comment thread"
                  onClick={handleCloseMobileStudio}
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </Button>
              </div>
              {/* Video Context Strip */}
              <div className="flex flex-col justify-between gap-3 rounded-md border border-border bg-surface-muted/50 p-2.5 sm:flex-row sm:items-center">
                <div className="flex min-w-0 items-center gap-3">
                  <div className="relative aspect-video w-24 shrink-0 overflow-hidden rounded-sm border border-border bg-surface-muted">
                    {!thumbFailed ? (
                      <Image
                        src={`https://i.ytimg.com/vi/${selectedComment.youtube_video_id}/mqdefault.jpg`}
                        alt={selectedComment.video_title || selectedComment.youtube_video_id}
                        width={96}
                        height={54}
                        unoptimized
                        onError={() => setThumbFailed(true)}
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-muted">
                        <Play className="h-5 w-5" aria-hidden="true" />
                      </div>
                    )}
                    {selectedComment.video_duration && (
                      <span className="absolute right-1 bottom-1 rounded-sm bg-black/80 px-1 font-mono text-[10px] text-white tabular-nums">
                        {selectedComment.video_duration}
                      </span>
                    )}
                  </div>

                  <div className="min-w-0 space-y-0.5">
                    <h2 className="truncate text-sm font-semibold">
                      {selectedComment.video_title || selectedComment.youtube_video_id}
                    </h2>
                    <p className="text-xs text-muted tabular-nums">
                      {selectedComment.video_published_at
                        ? `Published ${formatKolkataDateTime(selectedComment.video_published_at)}`
                        : "YouTube video"}
                      {selectedComment.video_view_count !== null
                        ? ` · ${selectedComment.video_view_count.toLocaleString()} views`
                        : ""}
                      {selectedComment.video_comment_count !== null
                        ? ` · ${selectedComment.video_comment_count.toLocaleString()} comments`
                        : ""}
                    </p>
                  </div>
                </div>

                <a
                  href={`${selectedComment.video_url}&lc=${selectedComment.youtube_comment_id}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex h-7 shrink-0 items-center justify-center gap-1 rounded-md px-2.5 text-xs font-medium text-muted hover:bg-surface-muted hover:text-foreground"
                >
                  Open on YouTube
                  <ExternalLink className="h-3 w-3" aria-hidden="true" />
                </a>
              </div>

              {/* Viewer Comment Block */}
              <div className="space-y-2.5 rounded-lg border border-border bg-surface-muted/40 p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="inline-flex size-7 shrink-0 items-center justify-center rounded-full border border-border bg-surface text-xs font-medium"
                    >
                      {getInitials(selectedComment.author_display_name)}
                    </span>
                    <span id="studio-comment-author" className="text-xs font-semibold">
                      {selectedComment.author_display_name}
                    </span>
                    <Badge
                      className={cn(
                        "rounded-full px-2",
                        intentBadgeClass(selectedComment.intent),
                      )}
                    >
                      {formatIntentLabel(selectedComment.intent)}
                    </Badge>
                    <span className="text-xs text-muted">
                      {formatRelativeTime(selectedComment.published_at)}
                    </span>
                    <span className="inline-flex items-center gap-1 text-xs text-muted tabular-nums">
                      <ThumbsUp className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>
                        {selectedComment.like_count}{" "}
                        {selectedComment.like_count === 1 ? "like" : "likes"}
                      </span>
                    </span>
                  </div>

                  {selectedComment.status !== "replied" && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => handleToggleIgnore(selectedComment)}
                      disabled={busyKey === `ignore-${selectedComment.id}`}
                    >
                      {selectedComment.status === "ignored" ? "Restore" : "Ignore"}
                    </Button>
                  )}
                </div>

                <p className="text-sm leading-relaxed whitespace-pre-wrap text-foreground">
                  {selectedComment.text}
                </p>

                {selectedComment.thread_replies.length > 0 && (
                  <div className="space-y-2 border-t border-border pt-2">
                    <button
                      type="button"
                      aria-expanded={threadExpanded}
                      onClick={() => setThreadExpanded((prev) => !prev)}
                      className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-muted hover:text-foreground"
                    >
                      <span>
                        {selectedComment.thread_replies.length}{" "}
                        {selectedComment.thread_replies.length === 1
                          ? "reply"
                          : "replies"}{" "}
                        in thread · {threadExpanded ? "Collapse thread" : "Expand thread"}
                      </span>
                      {threadExpanded ? (
                        <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </button>

                    {threadExpanded && (
                      <div className="space-y-2 border-l border-border pl-3">
                        {selectedComment.thread_replies.map((reply) => {
                          const isOwn = Boolean(
                            selectedComment.posting_channel_id &&
                              reply.author_channel_id === selectedComment.posting_channel_id,
                          );
                          return (
                            <div key={reply.youtube_reply_id} className="space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2 text-xs">
                                <span className="font-medium text-foreground">
                                  {reply.author_display_name}
                                </span>
                                {isOwn && <Badge tone="success">You</Badge>}
                                <span className="font-mono text-[11px] text-muted">
                                  {formatRelativeTime(reply.published_at)}
                                </span>
                              </div>
                              <p className="text-[13px] whitespace-pre-wrap text-muted">
                                {reply.text}
                              </p>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Suggested AI Reply Alternatives */}
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-[11px] font-medium tracking-wider text-muted uppercase">
                    Suggested reply alternatives
                  </h3>

                  <div className="flex flex-wrap items-center gap-1.5">
                    <Select
                      aria-label="Reply tone"
                      value={selectedTone}
                      onChange={(e) => setSelectedTone(e.target.value as ReplyTone)}
                      className="w-auto min-w-[138px]"
                    >
                      <option value="helpful">Tone: Helpful</option>
                      <option value="concise">Tone: Concise</option>
                      <option value="technical">Tone: Technical</option>
                    </Select>

                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-8"
                      onClick={() => handleGenerateDrafts(selectedComment.id)}
                      loading={generatingCommentId === selectedComment.id}
                      disabled={selectedComment.status === "ignored"}
                    >
                      {generatingCommentId !== selectedComment.id && (
                        <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      <span>
                        {generatingCommentId === selectedComment.id
                          ? "Generating..."
                          : "Generate drafts"}
                      </span>
                    </Button>
                  </div>
                </div>

                {selectedComment.drafts.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-border bg-surface-muted/30 p-4 text-center text-xs text-muted">
                    No AI reply drafts yet for this comment. Click{" "}
                    <span className="font-medium text-foreground">Generate drafts</span> above or
                    write a custom reply below.
                  </div>
                ) : (
                  <div className="space-y-2.5">
                    {selectedComment.drafts.map((draft) => {
                      const isEditing = editingDraftId === draft.id;
                      const cardBusy =
                        busyKey?.startsWith(`draft-${draft.id}-`) ||
                        busyKey === `preview-${draft.id}`;
                      return (
                        <article
                          key={draft.id}
                          className={cn(
                            "space-y-2.5 rounded-lg border border-l-[3px] p-3.5",
                            draftContainerClass(draft.state),
                          )}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Badge className="rounded-full border-sky-500/35 bg-sky-500/15 px-2 text-sky-700 dark:text-sky-300">
                                {formatToneLabel(draft.tone)}
                              </Badge>
                              <Badge
                                tone={
                                  draft.state === "approved" || draft.state === "posted"
                                    ? "success"
                                    : draft.state === "pending_review"
                                      ? "warning"
                                      : draft.state === "failed"
                                        ? "danger"
                                        : "neutral"
                                }
                                className="rounded-full px-2"
                              >
                                {formatDraftStateLabel(draft.state)}
                              </Badge>
                            </div>

                            <Badge
                              tone={
                                draft.state === "approved" || draft.state === "posted"
                                  ? "success"
                                  : "warning"
                              }
                              className="rounded-full px-2 font-mono tabular-nums"
                            >
                              {draft.quality_score}/100
                            </Badge>
                          </div>

                          {isEditing ? (
                            <div className="space-y-2">
                              <label htmlFor={`edit-draft-${draft.id}`} className="sr-only">
                                Edit {draft.tone} reply draft
                              </label>
                              <Textarea
                                id={`edit-draft-${draft.id}`}
                                rows={3}
                                value={editDraftText}
                                onChange={(e) => setEditDraftText(e.target.value)}
                              />
                              <div className="flex items-center justify-end gap-1.5">
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    setEditingDraftId(null);
                                    setEditDraftText("");
                                  }}
                                >
                                  Cancel
                                </Button>
                                <Button
                                  type="button"
                                  size="sm"
                                  onClick={() => handleSaveEditDraft(draft.id)}
                                  loading={busyKey === `draft-${draft.id}-edit`}
                                  disabled={Boolean(cardBusy) || !editDraftText.trim()}
                                >
                                  Save edit
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <p className="text-[13px] leading-relaxed whitespace-pre-wrap text-foreground">
                              {draft.text}
                            </p>
                          )}

                          {draft.last_error && (
                            <p className="text-xs text-red-700 dark:text-red-300">
                              {draft.last_error}
                            </p>
                          )}

                          {!isEditing && (
                            <div className="flex flex-wrap items-center justify-end gap-1.5 pt-0.5">
                              {draft.state === "approved" && (
                                <Button
                                  type="button"
                                  size="sm"
                                  className="bg-emerald-600 text-white hover:bg-emerald-500"
                                  aria-label={`Publish ${draft.tone} reply draft`}
                                  onClick={() =>
                                    handleOpenPublishPreview(selectedComment.id, {
                                      draftId: draft.id,
                                    })
                                  }
                                  loading={busyKey === `preview-${draft.id}`}
                                  disabled={!canPublish || Boolean(cardBusy)}
                                >
                                  {busyKey !== `preview-${draft.id}` && (
                                    <Play className="h-3 w-3 fill-current" aria-hidden="true" />
                                  )}
                                  <span>Publish Reply</span>
                                </Button>
                              )}

                              {draft.state === "pending_review" && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  aria-label={`Approve ${draft.tone} reply draft`}
                                  onClick={() => handleDraftAction(draft, "approve")}
                                  loading={busyKey === `draft-${draft.id}-approve`}
                                  disabled={Boolean(cardBusy)}
                                >
                                  {busyKey !== `draft-${draft.id}-approve` && (
                                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                                  )}
                                  <span>Approve</span>
                                </Button>
                              )}

                              {draft.state !== "posted" && (
                                <>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    aria-label={`Edit ${draft.tone} reply draft`}
                                    onClick={() => {
                                      setEditingDraftId(draft.id);
                                      setEditDraftText(draft.text);
                                    }}
                                    disabled={Boolean(cardBusy)}
                                  >
                                    <Pencil className="h-3 w-3" aria-hidden="true" />
                                    <span>Edit</span>
                                  </Button>

                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    aria-label={`Regenerate ${draft.tone} reply draft`}
                                    onClick={() => handleDraftAction(draft, "regenerate")}
                                    loading={busyKey === `draft-${draft.id}-regenerate`}
                                    disabled={Boolean(cardBusy)}
                                  >
                                    {busyKey !== `draft-${draft.id}-regenerate` && (
                                      <RefreshCw className="h-3 w-3" aria-hidden="true" />
                                    )}
                                    <span>Regenerate</span>
                                  </Button>

                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    aria-label={`Reject ${draft.tone} reply draft`}
                                    className="border-red-500/35 bg-red-500/10 text-red-700 hover:bg-red-500/20 dark:text-red-300"
                                    onClick={() => handleDraftAction(draft, "reject")}
                                    loading={busyKey === `draft-${draft.id}-reject`}
                                    disabled={Boolean(cardBusy)}
                                  >
                                    {busyKey !== `draft-${draft.id}-reject` && (
                                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                                    )}
                                    <span>Reject</span>
                                  </Button>
                                </>
                              )}

                              {draft.state === "posted" && draft.youtube_reply_id && (
                                <a
                                  href={`${selectedComment.video_url}&lc=${draft.youtube_reply_id}`}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-surface px-2.5 text-xs font-medium text-foreground hover:bg-surface-muted"
                                >
                                  <span>View posted reply</span>
                                  <ExternalLink className="h-3 w-3" aria-hidden="true" />
                                </a>
                              )}
                            </div>
                          )}
                        </article>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Custom Reply Composer */}
              <div className="space-y-2.5 rounded-lg border border-border bg-surface-muted/40 p-3">
                <label htmlFor="custom-reply-input" className="sr-only">
                  Write a custom reply to {selectedComment.author_display_name}
                </label>
                <Textarea
                  id="custom-reply-input"
                  rows={2}
                  value={customDraftValue}
                  onChange={(e) =>
                    setCustomTexts((prev) => ({
                      ...prev,
                      [selectedComment.id]: e.target.value,
                    }))
                  }
                  placeholder={`Write a custom reply to ${selectedComment.author_display_name}...`}
                />

                <div className="flex flex-col justify-between gap-2 pt-0.5 sm:flex-row sm:items-center">
                  <span className="text-xs text-muted">
                    {canPublish ? (
                      <>
                        Posting as {channel.posting_channel_name} · Explicit confirmation required
                      </>
                    ) : (
                      <>
                        {channel.connected
                          ? "Enable publishing in "
                          : "Connect Google and enable publishing in "}
                        <Link
                          href="/settings"
                          className="font-medium text-foreground underline underline-offset-2"
                        >
                          Settings
                        </Link>{" "}
                        before posting replies.
                      </>
                    )}
                  </span>

                  <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => handleSaveCustomDraft(selectedComment.id)}
                      loading={busyKey === `custom-${selectedComment.id}`}
                      disabled={!customDraftValue.trim()}
                    >
                      Save Draft
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() =>
                        handleOpenPublishPreview(selectedComment.id, {
                          text: customDraftValue,
                        })
                      }
                      loading={busyKey === `preview-custom-${selectedComment.id}`}
                      disabled={!canPublish || !customDraftValue.trim()}
                    >
                      Publish Reply
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Native <dialog> for explicit reply publish confirmation */}
      <dialog
        ref={confirmDialogRef}
        aria-labelledby="inbox-publish-dialog-title"
        onClose={() => {
          if (!publishingReply) setPublishPreview(null);
        }}
        className="m-auto w-full max-w-lg rounded-lg border border-border bg-surface p-0 text-foreground shadow-xl backdrop:bg-black/65"
      >
        {publishPreview && (
          <div className="space-y-4 p-5">
            <div className="space-y-1">
              <h2 id="inbox-publish-dialog-title" className="text-base font-semibold">
                Confirm Reply Publish to YouTube
              </h2>
              <p className="text-xs text-muted">
                This will immediately post your reply under{" "}
                <span className="font-medium text-foreground">
                  {publishPreview.author_display_name}
                </span>
                &apos;s comment.
              </p>
            </div>

            <div className="space-y-1.5 rounded-md border border-border bg-surface-muted/50 p-3 text-xs">
              <p>
                <span className="text-muted">Channel:</span>{" "}
                <span className="font-medium text-foreground">
                  {publishPreview.posting_channel_name}
                </span>
              </p>
              <p className="truncate">
                <span className="text-muted">Video:</span>{" "}
                <span className="font-medium text-foreground">
                  {publishPreview.video_title || publishPreview.youtube_video_id}
                </span>
              </p>
            </div>

            <div className="space-y-1">
              <p className="text-xs font-medium text-muted">Reply text to post</p>
              <div className="rounded-md border border-border bg-surface-muted/40 p-3 text-[13px] leading-relaxed whitespace-pre-wrap text-foreground">
                {publishPreview.text}
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <Button
                type="button"
                variant="outline"
                onClick={() => setPublishPreview(null)}
                disabled={publishingReply}
              >
                Cancel
              </Button>
              <Button
                type="button"
                className="bg-emerald-600 text-white hover:bg-emerald-500"
                onClick={handleConfirmPublish}
                loading={publishingReply}
              >
                {publishingReply ? "Publishing..." : "Confirm & Publish Reply"}
              </Button>
            </div>
          </div>
        )}
      </dialog>
    </div>
  );
}
