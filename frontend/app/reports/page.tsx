"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  Download,
  ExternalLink,
  MessageSquare,
  MonitorPlay,
  RefreshCw,
  Search,
  Shield,
  XCircle,
} from "lucide-react";
import {
  apiFetch,
  Channel,
  CommentReplyItem,
  CommentReportItem,
  CommentReportResponse,
  PublishingSettings,
} from "@/lib/api";
import { CommentReplyThread } from "@/components/comment-reply-thread";
import { useToast } from "@/components/toast-provider";
import { Badge, Button, Card, Input, Select } from "@/components/ui";
import { cn, formatKolkataDateTime } from "@/lib/utils";

type PeriodFilter = "all" | "day" | "week" | "month";
type SortOrder = "newest" | "oldest" | "score";

const STATE_OPTIONS = [
  { value: "", label: "State: All states" },
  { value: "posted", label: "State: Posted" },
  { value: "approved", label: "State: Approved" },
  { value: "scheduled", label: "State: Scheduled" },
  { value: "pending_review", label: "State: Pending review" },
  { value: "rejected", label: "State: Rejected" },
  { value: "failed", label: "State: Failed" },
  { value: "uncertain", label: "State: Uncertain" },
  { value: "superseded", label: "State: Superseded" },
];

const PERIOD_OPTIONS: Array<{ value: PeriodFilter; label: string }> = [
  { value: "all", label: "Period: All time" },
  { value: "day", label: "Period: Today (IST)" },
  { value: "week", label: "Period: This week (IST)" },
  { value: "month", label: "Period: This month (IST)" },
];

const SORT_OPTIONS: Array<{ value: SortOrder; label: string }> = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "score", label: "Highest score" },
];

function reportTone(state: string) {
  if (state === "posted" || state === "approved") return "success" as const;
  if (state === "pending_review" || state === "scheduled" || state === "publishing") {
    return "warning" as const;
  }
  if (state === "failed" || state === "uncertain") return "danger" as const;
  return "neutral" as const;
}

function rowAccentClass(state: string): string {
  if (state === "posted" || state === "approved") return "border-l-emerald-500";
  if (state === "pending_review" || state === "scheduled" || state === "publishing") {
    return "border-l-amber-500";
  }
  if (state === "failed" || state === "uncertain") return "border-l-red-500";
  return "border-l-transparent";
}

function formatStateLabel(state: string): string {
  switch (state) {
    case "pending_review":
      return "Pending Review";
    case "approved":
      return "Approved";
    case "scheduled":
      return "Scheduled";
    case "publishing":
      return "Publishing";
    case "posted":
      return "Posted";
    case "rejected":
      return "Rejected";
    case "failed":
      return "Failed";
    case "uncertain":
      return "Uncertain";
    case "superseded":
      return "Superseded";
    default:
      return state;
  }
}

function formatToneLabel(tone: string): string {
  if (!tone) return "Neutral";
  return tone.charAt(0).toUpperCase() + tone.slice(1).toLowerCase();
}

function tonePillClass(tone: string): string {
  const normalized = tone.toLowerCase();
  if (normalized === "insightful") {
    return "border-indigo-500/30 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300";
  }
  if (normalized === "curious") {
    return "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300";
  }
  if (normalized === "discussion") {
    return "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300";
  }
  if (normalized === "appreciative") {
    return "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
  }
  if (normalized === "contrarian") {
    return "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300";
  }
  return "border-border bg-surface-muted text-muted";
}

function ScoreRing({ score, state }: { score: number; state: string }) {
  const clamped = Math.max(0, Math.min(100, score));
  const strokeClass =
    state === "approved" || state === "posted"
      ? "text-emerald-500"
      : state === "failed" || state === "uncertain"
        ? "text-red-500"
        : "text-indigo-400";
  const r = 6;
  const c = 2 * Math.PI * r;
  const offset = c - (clamped / 100) * c;

  return (
    <svg className="h-3.5 w-3.5 -rotate-90 shrink-0" viewBox="0 0 16 16" aria-hidden="true">
      <circle
        cx="8"
        cy="8"
        r={r}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        className="text-border"
      />
      <circle
        cx="8"
        cy="8"
        r={r}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeDasharray={c}
        strokeDashoffset={offset}
        strokeLinecap="round"
        className={strokeClass}
      />
    </svg>
  );
}

function escapeCsvCell(val: string | number | null | undefined): string {
  const raw = String(val ?? "");
  const safe = /^[=+\-@]/.test(raw) ? `'${raw}` : raw;
  return `"${safe.replaceAll('"', '""')}"`;
}

function buildAuditSummaryLabel(items: CommentReportItem[]): string {
  if (items.length === 0) return "0 shown";
  const counts: Record<string, number> = {};
  for (const item of items) {
    counts[item.state] = (counts[item.state] ?? 0) + 1;
  }
  const parts: string[] = [];
  if (counts.pending_review) parts.push(`${counts.pending_review} Pending`);
  if (counts.approved) parts.push(`${counts.approved} Approved`);
  if (counts.scheduled) parts.push(`${counts.scheduled} Scheduled`);
  if (counts.posted) parts.push(`${counts.posted} Posted`);
  if (counts.rejected) parts.push(`${counts.rejected} Rejected`);
  const attention = (counts.failed ?? 0) + (counts.uncertain ?? 0);
  if (attention > 0) parts.push(`${attention} Attention`);
  return parts.length > 0 ? parts.slice(0, 3).join(" · ") : `${items.length} shown`;
}

export default function ReportsPage() {
  const toast = useToast();
  const [channels, setChannels] = useState<Channel[]>([]);
  const [channelId, setChannelId] = useState<string>("");
  const [stateFilter, setStateFilter] = useState<string>("");
  const [period, setPeriod] = useState<PeriodFilter>("all");
  const [sortOrder, setSortOrder] = useState<SortOrder>("newest");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [report, setReport] = useState<CommentReportResponse | null>(null);
  const [pubSettings, setPubSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [checkingReplies, setCheckingReplies] = useState(false);
  const [replyCheckMsg, setReplyCheckMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<Channel[]>("/api/channels")
      .then(setChannels)
      .catch(() => {});
    apiFetch<PublishingSettings>("/api/settings")
      .then(setPubSettings)
      .catch(() => {});
  }, []);

  function handleReplyPosted(commentId: number, reply: CommentReplyItem) {
    setReport((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        items: prev.items.map((item) => {
          if (item.id !== commentId) return item;
          const existing = item.replies ?? [];
          if (existing.some((r) => r.id === reply.id)) return item;
          return { ...item, replies: [...existing, reply] };
        }),
      };
    });
  }

  const loadReport = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams({ period });
    if (channelId) params.set("channel_id", channelId);
    if (stateFilter) params.set("state", stateFilter);

    try {
      const res = await apiFetch<CommentReportResponse>(
        `/api/comments/report?${params.toString()}`,
      );
      setReport(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load report");
    } finally {
      setLoading(false);
    }
  }, [channelId, stateFilter, period]);

  useEffect(() => {
    void loadReport();
  }, [loadReport]);

  async function handleCheckReplies() {
    setCheckingReplies(true);
    setReplyCheckMsg(null);
    try {
      const res = await toast.track(
        apiFetch<{ checked_comments: number; new_replies: number }>(
          "/api/comments/check-replies",
          { method: "POST" },
        ),
        {
          pending: "Checking for YouTube replies...",
          success: (r) =>
            `Checked ${r.checked_comments} posted comment(s); found ${r.new_replies} new repl${r.new_replies === 1 ? "y" : "ies"}.`,
          error: (err) => (err instanceof Error ? err.message : "Failed to check replies"),
        },
      );
      setReplyCheckMsg(
        `Checked ${res.checked_comments} posted comment(s); found ${res.new_replies} new repl${res.new_replies === 1 ? "y" : "ies"}.`,
      );
      await loadReport();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to check replies");
    } finally {
      setCheckingReplies(false);
    }
  }

  const visibleItems = useMemo(() => {
    const items = report?.items ?? [];
    const normalized = searchQuery.trim().toLowerCase();
    const filtered = normalized
      ? items.filter(
          (item) =>
            item.text.toLowerCase().includes(normalized) ||
            (item.video_title ?? "").toLowerCase().includes(normalized) ||
            item.youtube_video_id.toLowerCase().includes(normalized) ||
            item.channel_name.toLowerCase().includes(normalized) ||
            item.tone.toLowerCase().includes(normalized),
        )
      : items.slice();

    filtered.sort((a, b) => {
      if (sortOrder === "score") {
        return b.rank_score - a.rank_score || b.id - a.id;
      }
      const timeDiff = Date.parse(a.created_at) - Date.parse(b.created_at);
      if (sortOrder === "oldest") {
        return (Number.isNaN(timeDiff) ? 0 : timeDiff) || a.id - b.id;
      }
      return (Number.isNaN(timeDiff) ? 0 : -timeDiff) || b.id - a.id;
    });
    return filtered;
  }, [report, searchQuery, sortOrder]);

  function handleExportCsv() {
    const header = [
      "Channel",
      "Video",
      "Tone",
      "State",
      "AI Score",
      "Comment",
      "Created",
      "Approved",
      "Posted",
      "Replies",
      "YouTube Comment ID",
      "Error",
    ];
    const rows = visibleItems.map((item) =>
      [
        item.channel_name,
        item.video_title || item.youtube_video_id,
        item.tone,
        item.state,
        item.rank_score,
        item.text,
        item.created_at,
        item.approved_at ?? "",
        item.posted_at ?? "",
        item.replies?.length ?? 0,
        item.youtube_comment_id ?? "",
        item.last_error ?? "",
      ]
        .map(escapeCsvCell)
        .join(","),
    );
    const csv = [header.join(","), ...rows].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `comment-reports-${period}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const summary = report?.summary;

  const avgScore = useMemo(() => {
    const reportItems = report?.items ?? [];
    if (reportItems.length === 0) return null;
    const sum = reportItems.reduce((acc, item) => acc + item.rank_score, 0);
    return Math.round(sum / reportItems.length);
  }, [report]);

  const totalReplies = useMemo(
    () => (report?.items ?? []).reduce((acc, item) => acc + (item.replies?.length ?? 0), 0),
    [report],
  );

  const attentionCount = summary ? summary.failed + summary.uncertain : 0;
  const approvedPct =
    summary && summary.total > 0 ? Math.round((summary.approved / summary.total) * 100) : 0;
  const rejectedPct =
    summary && summary.total > 0 ? Math.round((summary.rejected / summary.total) * 100) : 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">
            Comment Reports
          </h1>
          <p className="text-[13px] text-muted">
            Inspect generated, approved, posted, rejected, and failed comments with reply tracking.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading || visibleItems.length === 0}
            onClick={handleExportCsv}
          >
            <Download className="h-3.5 w-3.5" />
            Export CSV
          </Button>
          <Button
            type="button"
            variant="primary"
            size="sm"
            disabled={checkingReplies}
            onClick={handleCheckReplies}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", checkingReplies && "animate-spin")} />
            {checkingReplies ? "Checking replies..." : "Check Replies"}
          </Button>
        </div>
      </div>

      {replyCheckMsg && (
        <Card className="border-emerald-500/30 bg-emerald-500/[0.04] px-3.5 py-2.5 text-xs text-foreground">
          {replyCheckMsg}
        </Card>
      )}

      {summary && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          <button
            type="button"
            aria-pressed={stateFilter === ""}
            onClick={() => setStateFilter("")}
            className={cn(
              "space-y-1.5 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
              stateFilter === "" ? "border-foreground/40" : "border-border",
            )}
          >
            <div className="flex items-center justify-between gap-2 text-xs text-muted">
              <span>Total Comments</span>
              <MessageSquare className="h-3.5 w-3.5 shrink-0" />
            </div>
            <p className="text-2xl font-semibold tabular-nums leading-tight">
              {summary.total}
            </p>
            <p className="text-[11px] leading-4 text-muted">
              {summary.pending_review} pending review
              {avgScore !== null ? ` · ${avgScore} avg score` : ""}
            </p>
          </button>

          <button
            type="button"
            aria-pressed={stateFilter === "posted"}
            onClick={() => setStateFilter(stateFilter === "posted" ? "" : "posted")}
            className={cn(
              "space-y-1.5 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
              stateFilter === "posted" ? "border-emerald-500/50" : "border-border",
            )}
          >
            <div className="flex items-center justify-between gap-2 text-xs text-muted">
              <span>Posted</span>
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
            </div>
            <p className="text-2xl font-semibold tabular-nums leading-tight">
              {summary.posted}
            </p>
            <p className="text-[11px] leading-4 text-muted">
              {totalReplies} {totalReplies === 1 ? "reply" : "replies"} tracked
            </p>
          </button>

          <button
            type="button"
            aria-pressed={stateFilter === "approved"}
            onClick={() => setStateFilter(stateFilter === "approved" ? "" : "approved")}
            className={cn(
              "space-y-1.5 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
              stateFilter === "approved" ? "border-emerald-500/50" : "border-border",
            )}
          >
            <div className="flex items-center justify-between gap-2 text-xs text-muted">
              <span>Approved</span>
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
            </div>
            <p className="text-2xl font-semibold tabular-nums leading-tight">
              {summary.approved}
            </p>
            <p className="text-[11px] leading-4 text-muted">
              {summary.scheduled > 0
                ? `${summary.scheduled} scheduled · ${approvedPct}% of total`
                : `${approvedPct}% of total`}
            </p>
          </button>

          <button
            type="button"
            aria-pressed={stateFilter === "rejected"}
            onClick={() => setStateFilter(stateFilter === "rejected" ? "" : "rejected")}
            className={cn(
              "space-y-1.5 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
              stateFilter === "rejected" ? "border-foreground/40" : "border-border",
            )}
          >
            <div className="flex items-center justify-between gap-2 text-xs text-muted">
              <span>Rejected</span>
              <XCircle className="h-3.5 w-3.5 shrink-0" />
            </div>
            <p className="text-2xl font-semibold tabular-nums leading-tight">
              {summary.rejected}
            </p>
            <p className="text-[11px] leading-4 text-muted">{rejectedPct}% rejected</p>
          </button>

          <button
            type="button"
            aria-pressed={stateFilter === "failed"}
            onClick={() => setStateFilter(stateFilter === "failed" ? "" : "failed")}
            className={cn(
              "col-span-2 space-y-1.5 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring sm:col-span-1",
              stateFilter === "failed" ? "border-red-500/50" : "border-border",
            )}
          >
            <div className="flex items-center justify-between gap-2 text-xs text-muted">
              <span>Failed / Uncertain</span>
              <Shield className="h-3.5 w-3.5 shrink-0" />
            </div>
            <p className="text-2xl font-semibold tabular-nums leading-tight">
              {attentionCount}
            </p>
            <div>
              <Badge tone={attentionCount === 0 ? "success" : "danger"}>
                {attentionCount === 0 ? "All healthy" : `${attentionCount} need attention`}
              </Badge>
            </div>
          </button>
        </div>
      )}

      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center">
        <div className="relative min-w-[200px] flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          <Input
            id="report-search"
            aria-label="Search comments or videos"
            placeholder="Search comments or videos..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="pl-8"
          />
        </div>

        <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
          <Select
            id="report-channel"
            aria-label="Filter by channel"
            value={channelId}
            onChange={(e) => setChannelId(e.target.value)}
            className="sm:w-44"
          >
            <option value="">Channel: All channels</option>
            {channels.map((ch) => (
              <option key={ch.id} value={String(ch.id)}>
                Channel: {ch.display_name}
              </option>
            ))}
          </Select>

          <Select
            id="report-state"
            aria-label="Filter by state"
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value)}
            className="sm:w-40"
          >
            {STATE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>

          <Select
            id="report-period"
            aria-label="Filter by period"
            value={period}
            onChange={(e) => setPeriod(e.target.value as PeriodFilter)}
            className="sm:w-40"
          >
            {PERIOD_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>

          <Select
            id="report-sort"
            aria-label="Sort comments"
            value={sortOrder}
            onChange={(e) => setSortOrder(e.target.value as SortOrder)}
            className="sm:w-36"
          >
            {SORT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>
        </div>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <Card className="p-5 text-[13px] text-muted">Loading report...</Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
            <h2 className="text-sm font-semibold">Comment Audit Log</h2>
            <Badge tone="neutral">{buildAuditSummaryLabel(visibleItems)}</Badge>
          </div>

          {visibleItems.length === 0 ? (
            <div className="p-5 text-[13px] text-muted">
              No comments match the selected filters.
            </div>
          ) : (
            <div className="divide-y divide-border">
              {visibleItems.map((item) => {
                const videoTitle = item.video_title || item.youtube_video_id;
                const needsReview =
                  item.state === "pending_review" ||
                  item.state === "failed" ||
                  item.state === "uncertain";
                const canPublish = item.state === "approved";
                const threadUrl =
                  item.state === "posted" && item.youtube_comment_id
                    ? `https://www.youtube.com/watch?v=${item.youtube_video_id}&lc=${item.youtube_comment_id}`
                    : null;

                return (
                  <article
                    key={item.id}
                    className={cn(
                      "space-y-3 border-l-[3px] p-4 transition-colors hover:bg-surface-muted/30",
                      rowAccentClass(item.state),
                    )}
                  >
                    <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-medium text-muted">{item.channel_name}</span>
                          <span className="text-muted" aria-hidden="true">
                            ·
                          </span>
                          <Badge tone={reportTone(item.state)}>
                            {formatStateLabel(item.state)}
                          </Badge>
                          <span
                            className={cn(
                              "inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-medium leading-4",
                              tonePillClass(item.tone),
                            )}
                          >
                            {formatToneLabel(item.tone)}
                          </span>
                          <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted">
                            <ScoreRing score={item.rank_score} state={item.state} />
                            <span className="tabular-nums">{item.rank_score}/100 AI score</span>
                          </span>
                        </div>

                        <p className="text-[13.5px] leading-relaxed text-foreground">
                          {item.text}
                        </p>

                        <p className="font-mono text-xs text-muted tabular-nums">
                          Created {formatKolkataDateTime(item.created_at)}
                          {item.approved_at
                            ? ` → Approved ${formatKolkataDateTime(item.approved_at)}`
                            : ""}
                          {item.posted_at
                            ? ` → Posted ${formatKolkataDateTime(item.posted_at)}`
                            : ""}
                          {item.youtube_comment_id
                            ? ` · YouTube ID: ${item.youtube_comment_id}`
                            : ""}
                        </p>
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-2 lg:flex-col lg:items-end">
                        <a
                          href={item.video_url}
                          target="_blank"
                          rel="noreferrer"
                          title={videoTitle}
                          className="inline-flex w-fit max-w-full shrink-0 items-center gap-1.5 rounded-md border border-border bg-surface-muted/40 px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-surface-muted"
                        >
                          <MonitorPlay className="h-3.5 w-3.5 shrink-0 text-muted" />
                          <span className="max-w-[240px] truncate">{videoTitle}</span>
                          <ExternalLink className="h-3 w-3 shrink-0 text-muted" />
                        </a>

                        {needsReview && (
                          <Link
                            href={`/queue?video=${item.video_id}`}
                            className="inline-flex h-7 w-fit items-center gap-1 rounded-md border border-border bg-surface px-2.5 text-xs font-medium text-foreground shadow-xs transition-colors hover:bg-surface-muted"
                          >
                            Review
                            <ArrowRight className="h-3 w-3" />
                          </Link>
                        )}
                        {canPublish && (
                          <Link
                            href={`/queue?video=${item.video_id}`}
                            className="inline-flex h-7 w-fit items-center gap-1 rounded-md border border-border bg-surface px-2.5 text-xs font-medium text-foreground shadow-xs transition-colors hover:bg-surface-muted"
                          >
                            Publish
                            <ArrowRight className="h-3 w-3" />
                          </Link>
                        )}
                        {threadUrl && (
                          <a
                            href={threadUrl}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex h-7 w-fit items-center gap-1 rounded-md border border-border bg-surface px-2.5 text-xs font-medium text-foreground shadow-xs transition-colors hover:bg-surface-muted"
                          >
                            View Thread
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    </div>

                    {item.last_error && (
                      <p className="rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1.5 text-xs text-red-700 dark:text-red-300">
                        {item.last_error}
                      </p>
                    )}

                    <CommentReplyThread
                      commentId={item.id}
                      youtubeVideoId={item.youtube_video_id}
                      youtubeCommentId={item.youtube_comment_id}
                      commentState={item.state}
                      replies={item.replies}
                      postingChannelId={
                        item.posting_channel_id ?? pubSettings?.posting_channel_id
                      }
                      postingChannelName={pubSettings?.posting_channel_name}
                      canReply={Boolean(
                        pubSettings?.connected && pubSettings?.publishing_enabled,
                      )}
                      onReplyPosted={(reply) => handleReplyPosted(item.id, reply)}
                    />
                  </article>
                );
              })}
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
