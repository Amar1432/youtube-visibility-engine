"use client";

import { useCallback, useEffect, useState } from "react";
import { ExternalLink, MessageSquareReply, RefreshCw } from "lucide-react";
import { apiFetch, Channel, CommentReportResponse } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";
import { formatKolkataDateTime } from "@/lib/utils";

function reportTone(state: string) {
  if (state === "posted" || state === "approved") return "success" as const;
  if (state === "scheduled" || state === "publishing") return "warning" as const;
  if (state === "failed" || state === "uncertain") return "danger" as const;
  return "neutral" as const;
}

const STATE_OPTIONS = [
  { value: "", label: "All states" },
  { value: "posted", label: "Posted" },
  { value: "approved", label: "Approved" },
  { value: "scheduled", label: "Scheduled" },
  { value: "pending_review", label: "Pending review" },
  { value: "rejected", label: "Rejected" },
  { value: "failed", label: "Failed" },
  { value: "uncertain", label: "Uncertain" },
  { value: "superseded", label: "Superseded" },
];

const PERIOD_OPTIONS = [
  { value: "all", label: "All time" },
  { value: "day", label: "Today (IST)" },
  { value: "week", label: "This week (IST)" },
  { value: "month", label: "This month (IST)" },
] as const;

export default function ReportsPage() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [channelId, setChannelId] = useState<string>("");
  const [stateFilter, setStateFilter] = useState<string>("");
  const [period, setPeriod] = useState<"all" | "day" | "week" | "month">("all");
  const [report, setReport] = useState<CommentReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [checkingReplies, setCheckingReplies] = useState(false);
  const [replyCheckMsg, setReplyCheckMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<Channel[]>("/api/channels")
      .then(setChannels)
      .catch(() => {});
  }, []);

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
      const res = await apiFetch<{ checked_comments: number; new_replies: number }>(
        "/api/comments/check-replies",
        { method: "POST" },
      );
      setReplyCheckMsg(
        `Checked ${res.checked_comments} posted comment(s); found ${res.new_replies} new repl${res.new_replies === 1 ? "y" : "ies"}.`,
      );
      await loadReport();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to check replies",
      );
    } finally {
      setCheckingReplies(false);
    }
  }

  const summary = report?.summary;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">
            Comment Reports
          </h1>
          <p className="text-sm text-muted">
            Inspect generated, approved, posted, rejected, and failed comments
            filtered by channel.
          </p>
        </div>
        <Button
          variant="outline"
          disabled={checkingReplies}
          onClick={handleCheckReplies}
        >
          <RefreshCw
            className={`mr-1.5 h-3.5 w-3.5 ${checkingReplies ? "animate-spin" : ""}`}
          />
          {checkingReplies ? "Checking replies..." : "Check Replies"}
        </Button>
      </div>

      {replyCheckMsg && (
        <Card className="p-3 text-xs text-muted">{replyCheckMsg}</Card>
      )}

      <Card className="p-4">
        <div className="grid gap-3 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted">
              Channel
            </label>
            <select
              className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-foreground"
              value={channelId}
              onChange={(e) => setChannelId(e.target.value)}
            >
              <option value="">All channels</option>
              {channels.map((ch) => (
                <option key={ch.id} value={String(ch.id)}>
                  {ch.display_name} ({ch.youtube_channel_id})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted">
              State
            </label>
            <select
              className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-foreground"
              value={stateFilter}
              onChange={(e) => setStateFilter(e.target.value)}
            >
              {STATE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted">
              Period
            </label>
            <select
              className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-foreground"
              value={period}
              onChange={(e) =>
                setPeriod(e.target.value as "all" | "day" | "week" | "month")
              }
            >
              {PERIOD_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </Card>

      {summary && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <Card className="p-4">
            <p className="text-xs text-muted">Total</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">
              {summary.total}
            </p>
          </Card>
          <Card className="p-4">
            <p className="text-xs text-muted">Posted</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">
              {summary.posted}
            </p>
          </Card>
          <Card className="p-4">
            <p className="text-xs text-muted">Approved</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">
              {summary.approved}
            </p>
          </Card>
          <Card className="p-4">
            <p className="text-xs text-muted">Rejected</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">
              {summary.rejected}
            </p>
          </Card>
          <Card className="p-4">
            <p className="text-xs text-muted">Failed / Uncertain</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">
              {summary.failed + summary.uncertain}
            </p>
          </Card>
        </div>
      )}

      {error && (
        <Card className="border-red-500/40 p-4 text-sm text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <p className="text-sm text-muted">Loading report...</p>
      ) : !report || report.items.length === 0 ? (
        <Card className="p-6 text-sm text-muted">
          No comments match the selected filters.
        </Card>
      ) : (
        <div className="space-y-3">
          {report.items.map((item) => (
            <Card key={item.id} className="p-4 space-y-2">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge>{item.channel_name}</Badge>
                  <Badge>{item.tone}</Badge>
                  <Badge tone={reportTone(item.state)}>{item.state}</Badge>
                  <span className="text-xs text-muted">
                    Score {item.rank_score}/100 (AI estimate)
                  </span>
                </div>
                <a
                  href={item.video_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 text-xs font-medium underline underline-offset-4"
                >
                  {item.video_title || item.youtube_video_id}
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              </div>

              <p className="text-sm leading-relaxed">{item.text}</p>

              <p className="text-xs text-muted">
                Created: {formatKolkataDateTime(item.created_at)}
                {item.approved_at
                  ? ` · Approved: ${formatKolkataDateTime(item.approved_at)}`
                  : ""}
                {item.posted_at
                  ? ` · Posted: ${formatKolkataDateTime(item.posted_at)}`
                  : ""}
                {item.youtube_comment_id
                  ? ` · YouTube ID: ${item.youtube_comment_id}`
                  : ""}
              </p>

              {item.last_error && (
                <p className="text-xs text-red-600 dark:text-red-400">
                  {item.last_error}
                </p>
              )}

              {item.replies && item.replies.length > 0 && (
                <div className="mt-2 space-y-2 rounded-lg border border-border bg-surface-muted/40 p-3">
                  <p className="inline-flex items-center gap-1.5 text-xs font-medium text-muted">
                    <MessageSquareReply className="h-3.5 w-3.5" />
                    Replies ({item.replies.length})
                  </p>
                  {item.replies.map((reply) => (
                    <div
                      key={reply.id}
                      className="border-l-2 border-emerald-500/50 pl-3 text-xs space-y-0.5"
                    >
                      <div className="flex flex-wrap items-center gap-2 text-muted">
                        <span className="font-medium text-foreground">
                          {reply.author_display_name}
                        </span>
                        {reply.published_at && (
                          <span>{formatKolkataDateTime(reply.published_at)}</span>
                        )}
                        <a
                          href={`https://www.youtube.com/watch?v=${item.youtube_video_id}&lc=${reply.youtube_reply_id}`}
                          target="_blank"
                          rel="noreferrer"
                          className="underline underline-offset-2"
                        >
                          View on YouTube
                        </a>
                      </div>
                      <p className="text-sm text-foreground">{reply.text}</p>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
