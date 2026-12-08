"use client";

import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  Bell,
  Check,
  CheckCircle2,
  Download,
  MessageSquareText,
  Play,
  Radio,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { AutomationSettingsCard } from "@/components/automation-settings-card";
import { DashboardActivityChart } from "@/components/dashboard-activity-chart";
import { Badge, Button, Card } from "@/components/ui";
import {
  Analytics,
  apiFetch,
  Channel,
  CommentGroup,
  CommentReportItem,
  CommentReportResponse,
  PublishingSettings,
  VideoItem,
} from "@/lib/api";
import { cn, formatKolkataDateTime } from "@/lib/utils";

const PERIODS: Array<{ value: "day" | "week" | "month"; label: string }> = [
  { value: "day", label: "Today" },
  { value: "week", label: "This week" },
  { value: "month", label: "This month" },
];

interface ActivityEvent {
  id: string;
  ts: number;
  timeLabel: string;
  kind: "video" | "draft" | "approved" | "posted";
  text: string;
}

function VideoThumb({ youtubeVideoId, title }: { youtubeVideoId: string; title: string }) {
  const [failed, setFailed] = useState(false);
  return (
    <div className="relative aspect-video w-20 shrink-0 overflow-hidden rounded border border-border bg-surface-muted">
      {!failed ? (
        <Image
          src={`https://i.ytimg.com/vi/${youtubeVideoId}/mqdefault.jpg`}
          alt={title}
          width={80}
          height={45}
          unoptimized
          onError={() => setFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : (
        <div className="flex h-full w-full items-center justify-center text-muted">
          <Play className="h-3.5 w-3.5" />
        </div>
      )}
    </div>
  );
}

function QuotaRow({
  label,
  used,
  limit,
  unit,
}: {
  label: string;
  used: number;
  limit: number;
  unit: string;
}) {
  const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="font-medium text-foreground">{label}</span>
        <span className="tabular-nums text-muted">
          {used} / {limit} {unit} ({pct}%)
        </span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-muted">
        <div
          className={cn(
            "h-full rounded-full transition-all",
            pct >= 90 ? "bg-amber-500" : "bg-emerald-500",
          )}
          style={{ width: `${Math.max(used > 0 ? 4 : 0, pct)}%` }}
        />
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const [period, setPeriod] = useState<"day" | "week" | "month">("day");
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [videos, setVideos] = useState<VideoItem[]>([]);
  const [queueGroups, setQueueGroups] = useState<CommentGroup[]>([]);
  const [reportItems, setReportItems] = useState<CommentReportItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [approvingId, setApprovingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const [analyticsRes, settingsRes, channelsRes, videosRes, queueRes, reportRes] =
        await Promise.all([
          apiFetch<Analytics>(`/api/analytics?period=${period}`),
          apiFetch<PublishingSettings>("/api/settings"),
          apiFetch<Channel[]>("/api/channels"),
          apiFetch<VideoItem[]>("/api/videos?limit=8"),
          apiFetch<CommentGroup[]>("/api/comments"),
          apiFetch<CommentReportResponse>(`/api/comments/report?period=${period}`),
        ]);
      setAnalytics(analyticsRes);
      setSettings(settingsRes);
      setChannels(channelsRes);
      setVideos(videosRes);
      setQueueGroups(queueRes);
      setReportItems(reportRes.items);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard");
    } finally {
      setLoading(false);
    }
  }, [period]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  async function handleQuickApprove(commentId: number) {
    setApprovingId(commentId);
    setError(null);
    try {
      await apiFetch(`/api/comments/${commentId}/approve`, { method: "POST" });
      await loadDashboard();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to approve draft");
    } finally {
      setApprovingId(null);
    }
  }

  function handleExportCsv() {
    const header = ["Channel", "Video", "Tone", "State", "Score", "Text", "Created"];
    const escape = (val: string | number | null | undefined) =>
      `"${String(val ?? "").replaceAll('"', '""')}"`;
    const rows = reportItems.map((item) =>
      [
        item.channel_name,
        item.video_title || item.youtube_video_id,
        item.tone,
        item.state,
        item.rank_score,
        item.text,
        item.created_at,
      ]
        .map(escape)
        .join(","),
    );
    const csv = [header.join(","), ...rows].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `visibility-report-${period}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const healthyChannels = channels.filter((c) => c.subscription?.status === "active").length;
  const healthPct =
    channels.length > 0 ? Math.round((healthyChannels / channels.length) * 100) : 0;

  const recentVideos = useMemo(() => {
    const queueMap = new Map(queueGroups.map((g) => [g.video_id, g]));
    if (videos.length > 0) {
      return videos.slice(0, 5).map((v) => ({
        videoId: v.id,
        youtubeVideoId: v.youtube_video_id,
        title: v.title || v.youtube_video_id,
        channelName: v.channel_name,
        viewCount: v.view_count,
        processingState: v.processing_state,
        comments: queueMap.get(v.id)?.comments ?? [],
      }));
    }
    return queueGroups.slice(0, 5).map((g) => ({
      videoId: g.video_id,
      youtubeVideoId: g.youtube_video_id,
      title: g.title || g.youtube_video_id,
      channelName: g.channel_name,
      viewCount: g.view_count,
      processingState: g.processing_state,
      comments: g.comments,
    }));
  }, [videos, queueGroups]);

  const totalViews = useMemo(() => {
    const seen = new Set<number>();
    let total = 0;
    for (const v of recentVideos) {
      if (!seen.has(v.videoId) && v.viewCount !== null) {
        seen.add(v.videoId);
        total += v.viewCount;
      }
    }
    return total;
  }, [recentVideos]);

  const pendingDrafts = useMemo(
    () =>
      queueGroups.flatMap((g) =>
        g.comments
          .filter((c) => c.state === "pending_review")
          .map((c) => ({
            ...c,
            channelName: g.channel_name,
            videoTitle: g.title || g.youtube_video_id,
          })),
      ),
    [queueGroups],
  );

  const approvedReadyCount = useMemo(
    () =>
      queueGroups.reduce(
        (acc, g) => acc + g.comments.filter((c) => c.state === "approved").length,
        0,
      ),
    [queueGroups],
  );

  const avgScore = useMemo(() => {
    const scored =
      reportItems.length > 0
        ? reportItems.map((i) => i.rank_score)
        : queueGroups.flatMap((g) => g.comments.map((c) => c.rank_score));
    if (scored.length === 0) return null;
    return Math.round(scored.reduce((a, b) => a + b, 0) / scored.length);
  }, [reportItems, queueGroups]);

  const distinctVideosWithDrafts = useMemo(() => {
    if (reportItems.length > 0) {
      return new Set(reportItems.map((i) => i.video_id)).size;
    }
    return queueGroups.length;
  }, [reportItems, queueGroups]);

  const activityFeed = useMemo<ActivityEvent[]>(() => {
    const events: ActivityEvent[] = [];
    for (const v of videos.slice(0, 6)) {
      const ts = Date.parse(v.detected_at);
      if (!Number.isNaN(ts)) {
        events.push({
          id: `v-${v.id}`,
          ts,
          timeLabel: formatKolkataDateTime(v.detected_at),
          kind: "video",
          text: `New video detected: ${v.title || v.youtube_video_id}`,
        });
      }
    }
    for (const g of queueGroups.slice(0, 6)) {
      const first = g.comments[0];
      if (first) {
        const ts = Date.parse(first.created_at);
        if (!Number.isNaN(ts)) {
          events.push({
            id: `g-${g.video_id}`,
            ts,
            timeLabel: formatKolkataDateTime(first.created_at),
            kind: "draft",
            text: `${g.comments.length} AI drafts ready for '${g.title || g.youtube_video_id}'`,
          });
        }
      }
      for (const c of g.comments) {
        if (c.approved_at) {
          const ts = Date.parse(c.approved_at);
          if (!Number.isNaN(ts)) {
            events.push({
              id: `a-${c.id}`,
              ts,
              timeLabel: formatKolkataDateTime(c.approved_at),
              kind: "approved",
              text: `Approved ${c.tone} draft on ${g.channel_name}`,
            });
          }
        }
        if (c.posted_at) {
          const ts = Date.parse(c.posted_at);
          if (!Number.isNaN(ts)) {
            events.push({
              id: `p-${c.id}`,
              ts,
              timeLabel: formatKolkataDateTime(c.posted_at),
              kind: "posted",
              text: `Published comment on '${g.title || g.youtube_video_id}'`,
            });
          }
        }
      }
    }
    return events.sort((a, b) => b.ts - a.ts).slice(0, 6);
  }, [videos, queueGroups]);

  const pubUsed = settings?.daily_used_count ?? 0;
  const pubLimit = settings?.daily_publish_limit ?? 20;
  const pubPct = pubLimit > 0 ? Math.min(100, Math.round((pubUsed / pubLimit) * 100)) : 0;

  const genUsed = settings?.daily_generation_used ?? 0;
  const genLimit = settings?.daily_generation_limit ?? 30;
  const followUsed = settings?.active_follows_count ?? channels.length;
  const followLimit = settings?.follow_limit ?? 20;

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Dashboard</h1>
          <p className="text-[13px] text-muted">
            Monitoring, AI comment generation, and YouTube publishing summary (Asia/Kolkata timezone).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex gap-1 rounded-lg border border-border bg-surface-muted/60 p-1">
            {PERIODS.map((p) => (
              <Button
                key={p.value}
                size="sm"
                variant={period === p.value ? "primary" : "ghost"}
                onClick={() => setPeriod(p.value)}
              >
                {p.label}
              </Button>
            ))}
          </div>
          <Button
            type="button"
            variant="outline"
            size="icon"
            aria-label="Refresh dashboard"
            disabled={loading}
            onClick={loadDashboard}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={handleExportCsv}>
            <Download className="h-3.5 w-3.5" />
            Export Report
          </Button>
        </div>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Card className="p-4 space-y-2">
          <div className="flex items-center justify-between text-xs font-medium text-muted">
            <span>Active Channels</span>
            <Radio className="h-3.5 w-3.5" />
          </div>
          <div>
            <p className="text-2xl font-semibold tabular-nums">
              {analytics?.active_subscriptions ?? "—"}
            </p>
            <p className="mt-0.5 text-xs text-muted">Live WebSub subscriptions</p>
          </div>
          <Badge tone={healthPct === 100 ? "success" : channels.length > 0 ? "warning" : "neutral"}>
            {channels.length > 0 ? `${healthPct}% Healthy` : "No channels"}
          </Badge>
        </Card>

        <Card className="p-4 space-y-2">
          <div className="flex items-center justify-between text-xs font-medium text-muted">
            <span>Videos Detected</span>
            <svg className="h-4 w-8 text-muted" viewBox="0 0 32 14" aria-hidden="true">
              <polyline
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                points="1,12 8,9 15,11 22,5 31,2"
              />
            </svg>
          </div>
          <div>
            <p className="text-2xl font-semibold tabular-nums">
              {analytics?.videos_detected ?? "—"}
            </p>
            <p className="mt-0.5 text-xs text-muted">
              {totalViews.toLocaleString()} total views
            </p>
          </div>
          <Badge tone="success">
            +{analytics?.videos_detected ?? 0} in period
          </Badge>
        </Card>

        <Card className="p-4 space-y-2">
          <div className="flex items-center justify-between text-xs font-medium text-muted">
            <span>Comments Generated</span>
            <MessageSquareText className="h-3.5 w-3.5" />
          </div>
          <div>
            <p className="text-2xl font-semibold tabular-nums">
              {analytics?.comments_generated ?? "—"}
            </p>
            <p className="mt-0.5 text-xs text-muted">
              AI drafts across {distinctVideosWithDrafts} videos
            </p>
          </div>
          <Badge tone="neutral">
            {avgScore !== null ? `${avgScore}/100 avg score` : "No scores yet"}
          </Badge>
        </Card>

        <Card className="p-4 space-y-2">
          <div className="flex items-center justify-between text-xs font-medium text-muted">
            <span>Comments Approved</span>
            <CheckCircle2 className="h-3.5 w-3.5" />
          </div>
          <div>
            <p className="text-2xl font-semibold tabular-nums">
              {analytics?.comments_approved ?? "—"}
            </p>
            <p className="mt-0.5 text-xs text-muted">
              {approvedReadyCount} ready to publish
            </p>
          </div>
          <Badge tone={pendingDrafts.length > 0 ? "warning" : "success"}>
            {pendingDrafts.length > 0 ? "Pending action" : "All reviewed"}
          </Badge>
        </Card>

        <Card className="p-4 space-y-2">
          <div className="flex items-center justify-between text-xs font-medium text-muted">
            <span>Comments Published</span>
            <CheckCircle2 className="h-3.5 w-3.5" />
          </div>
          <div>
            <p className="text-2xl font-semibold tabular-nums">
              {analytics?.comments_posted ?? "—"}
            </p>
            <p className="mt-0.5 text-xs text-muted">
              {pubUsed} of {pubLimit} daily limit
            </p>
          </div>
          <Badge tone="neutral">{pubPct}% used</Badge>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <DashboardActivityChart
            items={reportItems}
            period={period}
            totals={{
              generated: analytics?.comments_generated ?? 0,
              approved: analytics?.comments_approved ?? 0,
              published: analytics?.comments_posted ?? 0,
            }}
          />

          <Card className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold">Recently Detected Videos &amp; Draft Status</h2>
              <Link
                href="/videos"
                className="text-xs font-medium text-muted hover:text-foreground"
              >
                All videos →
              </Link>
            </div>

            {recentVideos.length === 0 ? (
              <p className="p-4 text-[13px] text-muted">No detected videos yet.</p>
            ) : (
              <div className="divide-y divide-border">
                {recentVideos.map((v) => {
                  const pCount = v.comments.filter((c) => c.state === "pending_review").length;
                  const aCount = v.comments.filter((c) => c.state === "approved").length;
                  const sCount = v.comments.filter((c) => c.state === "scheduled").length;
                  const postCount = v.comments.filter((c) => c.state === "posted").length;
                  return (
                    <div
                      key={v.videoId}
                      className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <VideoThumb youtubeVideoId={v.youtubeVideoId} title={v.title} />
                        <div className="min-w-0">
                          <p className="truncate text-[13px] font-medium">{v.title}</p>
                          <p className="text-xs text-muted">
                            {v.channelName}
                            {v.viewCount !== null
                              ? ` · ${v.viewCount.toLocaleString()} views`
                              : ""}
                          </p>
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-2">
                        {pCount > 0 && <Badge tone="warning">{pCount} Pending</Badge>}
                        {aCount > 0 && <Badge tone="success">{aCount} Approved</Badge>}
                        {sCount > 0 && <Badge tone="warning">{sCount} Scheduled</Badge>}
                        {postCount > 0 && <Badge tone="success">{postCount} Posted</Badge>}
                        {v.comments.length === 0 && (
                          <Badge tone="neutral">{v.processingState}</Badge>
                        )}
                        <Link
                          href="/queue"
                          className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-surface px-2.5 text-xs font-medium hover:bg-surface-muted"
                        >
                          Review Drafts
                          <ArrowRight className="h-3 w-3" />
                        </Link>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </div>

        <div className="space-y-4">
          <Card className="p-4 space-y-3.5">
            <h2 className="text-sm font-semibold">Workspace Quotas &amp; Limits</h2>
            <QuotaRow
              label="Daily Draft Generation"
              used={genUsed}
              limit={genLimit}
              unit="used"
            />
            <QuotaRow
              label="Daily YouTube Publishing"
              used={pubUsed}
              limit={pubLimit}
              unit="used"
            />
            <QuotaRow
              label="Monitored Channels"
              used={followUsed}
              limit={followLimit}
              unit="channels"
            />
          </Card>

          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Approval Queue Quick Actions</h2>
              <Badge tone={pendingDrafts.length > 0 ? "warning" : "neutral"}>
                {pendingDrafts.length} awaiting
              </Badge>
            </div>

            {pendingDrafts.length === 0 ? (
              <p className="text-xs text-muted">No drafts currently waiting for approval.</p>
            ) : (
              <div className="space-y-2.5">
                {pendingDrafts.slice(0, 3).map((draft) => (
                  <div
                    key={draft.id}
                    className="flex items-start justify-between gap-2.5 rounded-md border border-border bg-surface-muted/40 p-2.5"
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <p className="truncate text-xs font-medium">{draft.text}</p>
                      <p className="text-[11px] text-muted">
                        {draft.channelName} · {draft.rank_score}/100 ·{" "}
                        {formatKolkataDateTime(draft.created_at)}
                      </p>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={approvingId === draft.id}
                      onClick={() => handleQuickApprove(draft.id)}
                    >
                      <Check className="h-3 w-3" />
                      Approve
                    </Button>
                  </div>
                ))}
              </div>
            )}

            <Link
              href="/queue"
              className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-foreground"
            >
              View full approval queue
              <ArrowRight className="h-3 w-3" />
            </Link>
          </Card>

          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold">Live Activity Log</h2>
            {activityFeed.length === 0 ? (
              <p className="text-xs text-muted">No recent activity recorded yet.</p>
            ) : (
              <div className="space-y-2.5">
                {activityFeed.map((ev) => (
                  <div key={ev.id} className="flex items-start gap-2 text-xs">
                    <span className="mt-0.5 text-muted">
                      {ev.kind === "video" ? (
                        <Bell className="h-3.5 w-3.5" />
                      ) : ev.kind === "draft" ? (
                        <Sparkles className="h-3.5 w-3.5" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                      )}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="text-foreground">{ev.text}</p>
                      <p className="text-[11px] text-muted">{ev.timeLabel}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>

      <AutomationSettingsCard
        initialSettings={settings}
        onUpdated={(updated) => setSettings(updated)}
      />
    </div>
  );
}
