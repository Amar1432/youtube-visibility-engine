"use client";

import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  Clock,
  ExternalLink,
  Hourglass,
  ListVideo,
  Play,
  RefreshCw,
  Search,
} from "lucide-react";
import { apiFetch, CommentGroup, PublishingSettings, VideoItem } from "@/lib/api";
import { Badge, Button, buttonVariants, Card, Input, Select } from "@/components/ui";
import { cn, formatKolkataDateTime } from "@/lib/utils";

type PipelineBucket = "all" | "ready" | "processing" | "retry";
type SortOrder = "newest" | "views" | "channel";

function classifyState(v: VideoItem): Exclude<PipelineBucket, "all"> | "other" {
  if (v.processing_state === "generation_limited" || v.next_retry_at || v.processing_state === "failed") {
    return "retry";
  }
  if (v.processing_state === "ready" || v.processing_state === "eligible") {
    return "ready";
  }
  if (["pending", "processing", "generating"].includes(v.processing_state)) {
    return "processing";
  }
  return "other";
}

function stateTone(state: string, hasRetry: boolean) {
  if (state === "ready" || state === "eligible") return "success" as const;
  if (
    hasRetry ||
    ["pending", "processing", "generating", "generation_limited"].includes(state)
  ) {
    return "warning" as const;
  }
  if (state === "failed" || state === "unavailable") return "danger" as const;
  return "neutral" as const;
}

function rowAccentClass(state: string, hasRetry: boolean): string {
  const tone = stateTone(state, hasRetry);
  if (tone === "success") return "border-l-emerald-500";
  if (tone === "warning") return "border-l-amber-500";
  if (tone === "danger") return "border-l-red-500";
  return "border-l-transparent";
}

function stateLabel(v: VideoItem): string {
  if (v.processing_state === "generation_limited") return "Daily Limit Reached";
  if (v.next_retry_at) return "Retry Queued";
  if (v.processing_state === "ready") return "Drafts Ready";
  if (v.processing_state === "eligible") return "Eligible";
  if (!v.processing_state) return "Unknown";
  return v.processing_state.charAt(0).toUpperCase() + v.processing_state.slice(1);
}

function VideoThumbnail({ youtubeVideoId, title }: { youtubeVideoId: string; title: string }) {
  const [failed, setFailed] = useState(false);
  return (
    <div className="relative flex aspect-video w-full shrink-0 items-center justify-center overflow-hidden rounded-md border border-border bg-surface-muted sm:w-40">
      {!failed ? (
        <Image
          src={`https://i.ytimg.com/vi/${youtubeVideoId}/mqdefault.jpg`}
          alt={title}
          width={160}
          height={90}
          unoptimized
          onError={() => setFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : (
        <Play className="h-6 w-6 text-muted" aria-hidden="true" />
      )}
    </div>
  );
}

export default function VideosPage() {
  const [videos, setVideos] = useState<VideoItem[]>([]);
  const [queueGroups, setQueueGroups] = useState<CommentGroup[]>([]);
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [channelFilter, setChannelFilter] = useState("all");
  const [stateFilter, setStateFilter] = useState<PipelineBucket>("all");
  const [sortOrder, setSortOrder] = useState<SortOrder>("newest");

  const loadVideos = useCallback(async () => {
    setLoading(true);
    try {
      const [videosResp, queueResp, settingsResp] = await Promise.all([
        apiFetch<VideoItem[]>("/api/videos"),
        apiFetch<CommentGroup[]>("/api/comments").catch(() => []),
        apiFetch<PublishingSettings>("/api/settings").catch(() => null),
      ]);
      setVideos(videosResp);
      setQueueGroups(queueResp);
      if (settingsResp) setSettings(settingsResp);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load videos");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadVideos();
  }, [loadVideos]);

  const queueMap = useMemo(
    () => new Map(queueGroups.map((g) => [g.video_id, g])),
    [queueGroups],
  );

  const channelNames = useMemo(() => {
    const set = new Set<string>();
    for (const v of videos) {
      if (v.channel_name) set.add(v.channel_name);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [videos]);

  const counts = useMemo(() => {
    let ready = 0;
    let processing = 0;
    let retry = 0;
    let totalDrafts = 0;
    for (const v of videos) {
      const bucket = classifyState(v);
      if (bucket === "ready") ready += 1;
      else if (bucket === "processing") processing += 1;
      else if (bucket === "retry") retry += 1;
      totalDrafts += queueMap.get(v.id)?.comments.length ?? 0;
    }
    return { total: videos.length, ready, processing, retry, totalDrafts };
  }, [videos, queueMap]);

  const visibleVideos = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = videos.filter((v) => {
      if (channelFilter !== "all" && v.channel_name !== channelFilter) return false;
      if (stateFilter !== "all" && classifyState(v) !== stateFilter) return false;
      if (q) {
        const ctx = queueMap.get(v.id)?.context_json;
        const hay = [
          v.title ?? "",
          v.youtube_video_id,
          v.channel_name,
          ctx?.topic ?? "",
          ctx?.content_style ?? "",
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      if (sortOrder === "views") {
        return (b.view_count ?? -1) - (a.view_count ?? -1) || b.id - a.id;
      }
      if (sortOrder === "channel") {
        return a.channel_name.localeCompare(b.channel_name) || b.id - a.id;
      }
      const aTs = Date.parse(a.published_at ?? a.detected_at);
      const bTs = Date.parse(b.published_at ?? b.detected_at);
      return (Number.isNaN(bTs - aTs) ? 0 : bTs - aTs) || b.id - a.id;
    });

    return filtered;
  }, [videos, queueMap, channelFilter, stateFilter, searchQuery, sortOrder]);

  const genUsed = settings?.daily_generation_used ?? 0;
  const genLimit = settings?.daily_generation_limit ?? 30;

  return (
    <div className="space-y-4">
      <header className="flex flex-col gap-3 pb-1 md:flex-row md:items-end md:justify-between">
        <div className="space-y-1">
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Videos</h1>
          <p className="text-[13px] text-muted">
            Newest detections first, with metadata and AI draft generation status.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {settings && (
            <div className="inline-flex h-8 items-center gap-2 rounded-md border border-border bg-surface px-3 font-mono text-xs text-muted tabular-nums">
              <span className="h-1.5 w-1.5 rounded-full bg-blue-500 shrink-0" aria-hidden="true" />
              <span className="whitespace-nowrap">
                Daily generations: {genUsed} / {genLimit} · resets 12:00 AM IST
              </span>
            </div>
          )}

          <Button
            type="button"
            variant="outline"
            size="default"
            disabled={loading}
            onClick={loadVideos}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            Refresh
          </Button>
        </div>
      </header>

      <section
        aria-label="Video pipeline summary"
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
      >
        <button
          type="button"
          aria-pressed={stateFilter === "all"}
          onClick={() => setStateFilter("all")}
          className={cn(
            "flex h-full flex-col justify-between gap-2 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
            stateFilter === "all" ? "border-foreground/40" : "border-border",
          )}
        >
          <div className="flex w-full items-center justify-between gap-2">
            <span className="text-xs font-medium text-muted">Total Detected</span>
            <ListVideo className="h-4 w-4 text-muted" aria-hidden="true" />
          </div>
          <div className="flex w-full items-baseline justify-between gap-2">
            <span className="text-lg font-semibold tabular-nums">{counts.total}</span>
            <span className="text-xs text-muted">All channels</span>
          </div>
        </button>

        <button
          type="button"
          aria-pressed={stateFilter === "ready"}
          onClick={() => setStateFilter("ready")}
          className={cn(
            "flex h-full flex-col justify-between gap-2 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
            stateFilter === "ready" ? "border-emerald-500/50" : "border-border",
          )}
        >
          <div className="flex w-full items-center justify-between gap-2">
            <span className="text-xs font-medium text-muted">Drafts Ready</span>
            <CheckCircle2 className="h-4 w-4 text-emerald-500" aria-hidden="true" />
          </div>
          <div className="flex w-full items-baseline justify-between gap-2">
            <span className="text-lg font-semibold tabular-nums">{counts.ready}</span>
            <span className="text-xs font-medium text-emerald-700 dark:text-emerald-300 tabular-nums">
              {counts.totalDrafts} drafts ready
            </span>
          </div>
        </button>

        <button
          type="button"
          aria-pressed={stateFilter === "processing"}
          onClick={() => setStateFilter("processing")}
          className={cn(
            "flex h-full flex-col justify-between gap-2 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
            stateFilter === "processing" ? "border-blue-500/50" : "border-border",
          )}
        >
          <div className="flex w-full items-center justify-between gap-2">
            <span className="text-xs font-medium text-muted">Processing / Queued</span>
            <Hourglass className="h-4 w-4 text-blue-500" aria-hidden="true" />
          </div>
          <div className="flex w-full items-baseline justify-between gap-2">
            <span className="text-lg font-semibold tabular-nums">{counts.processing}</span>
            <span className="text-xs text-muted">
              {counts.processing === 0 ? "Pipeline idle" : "In progress"}
            </span>
          </div>
        </button>

        <button
          type="button"
          aria-pressed={stateFilter === "retry"}
          onClick={() => setStateFilter("retry")}
          className={cn(
            "flex h-full flex-col justify-between gap-2 rounded-lg border bg-surface p-3.5 text-left shadow-xs transition-colors hover:bg-surface-muted/40 focus-visible:outline-2 focus-visible:outline-ring",
            stateFilter === "retry" ? "border-amber-500/50" : "border-border",
          )}
        >
          <div className="flex w-full items-center justify-between gap-2">
            <span className="text-xs font-medium text-muted">Retry Due / Limit Paused</span>
            <Clock className="h-4 w-4 text-amber-500" aria-hidden="true" />
          </div>
          <div className="flex w-full items-baseline justify-between gap-2">
            <span className="text-lg font-semibold tabular-nums">{counts.retry}</span>
            <span className="text-xs text-muted">
              {counts.retry === 0 ? "Quota healthy" : "Needs attention"}
            </span>
          </div>
        </button>
      </section>

      <section
        aria-label="Filter videos"
        className="flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between"
      >
        <div className="flex flex-wrap items-center gap-2 flex-1 min-w-0">
          <div className="relative w-full sm:w-72">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
            />
            <Input
              id="search-videos-input"
              aria-label="Search video titles or topics"
              type="search"
              placeholder="Search video titles or topics..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="pl-8"
            />
          </div>

          <Select
            id="channel-filter-select"
            aria-label="Filter by channel"
            value={channelFilter}
            onChange={(e) => setChannelFilter(e.target.value)}
            className="sm:w-44"
          >
            <option value="all">All channels</option>
            {channelNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </Select>

          <Select
            id="state-filter-select"
            aria-label="Filter by processing state"
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value as PipelineBucket)}
            className="sm:w-44"
          >
            <option value="all">All states</option>
            <option value="ready">Drafts Ready</option>
            <option value="processing">Processing</option>
            <option value="retry">Retry Due / Paused</option>
          </Select>
        </div>

        <Select
          id="sort-videos-select"
          aria-label="Sort videos"
          value={sortOrder}
          onChange={(e) => setSortOrder(e.target.value as SortOrder)}
          className="sm:w-48"
        >
          <option value="newest">Sort: Newest published</option>
          <option value="views">Sort: Most views</option>
          <option value="channel">Sort: Channel A–Z</option>
        </Select>
      </section>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <Card className="p-5 text-[13px] text-muted">Loading videos...</Card>
      ) : visibleVideos.length === 0 ? (
        <Card className="p-5 text-[13px] text-muted">
          {videos.length === 0 ? "No detected videos yet." : "No videos match the current filters."}
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="divide-y divide-border">
            {visibleVideos.map((v) => {
              const title = v.title || `(Pending metadata: ${v.youtube_video_id})`;
              const group = queueMap.get(v.id);
              const comments = group?.comments ?? [];
              const pendingCount = comments.filter((c) => c.state === "pending_review").length;
              const approvedCount = comments.filter((c) => c.state === "approved").length;
              const tone = stateTone(v.processing_state, Boolean(v.next_retry_at));

              return (
                <article
                  key={v.id}
                  className={cn(
                    "flex flex-col justify-between gap-4 border-l-[3px] p-4 transition-colors hover:bg-surface-muted/30 lg:flex-row lg:items-center",
                    rowAccentClass(v.processing_state, Boolean(v.next_retry_at)),
                  )}
                >
                  <div className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-center">
                    <VideoThumbnail youtubeVideoId={v.youtube_video_id} title={title} />

                    <div className="min-w-0 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-sm font-semibold text-foreground">{title}</h2>
                        {v.is_short && (
                          <Badge tone="neutral" className="rounded-full px-2">
                            Short
                          </Badge>
                        )}
                        <Badge tone={tone} className="gap-1.5 rounded-full px-2">
                          <span
                            aria-hidden="true"
                            className={cn(
                              "h-1.5 w-1.5 rounded-full",
                              tone === "success"
                                ? "bg-emerald-500"
                                : tone === "warning"
                                  ? "bg-amber-500"
                                  : tone === "danger"
                                    ? "bg-red-500"
                                    : "bg-muted",
                            )}
                          />
                          {stateLabel(v)}
                        </Badge>
                      </div>

                      <p className="text-xs text-muted tabular-nums">
                        <span className="font-medium text-foreground">{v.channel_name}</span>
                        {" · Published "}
                        {formatKolkataDateTime(v.published_at)}
                        {" · "}
                        {v.view_count !== null
                          ? `${v.view_count.toLocaleString()} views`
                          : "Views unavailable"}
                      </p>

                      {(group?.context_json?.topic ||
                        group?.context_json?.content_style ||
                        comments.length > 0) && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {group?.context_json?.topic && (
                            <Badge className="rounded-full px-2">
                              {group.context_json.topic}
                            </Badge>
                          )}
                          {group?.context_json?.content_style && (
                            <Badge className="rounded-full px-2">
                              {group.context_json.content_style}
                            </Badge>
                          )}
                          {comments.length > 0 && (
                            <Badge className="rounded-full px-2 font-mono tabular-nums">
                              {[
                                pendingCount > 0 ? `${pendingCount} pending` : null,
                                approvedCount > 0 ? `${approvedCount} approved` : null,
                              ]
                                .filter(Boolean)
                                .join(" · ") || `${comments.length} drafts`}
                            </Badge>
                          )}
                        </div>
                      )}

                      {v.next_retry_at && (
                        <p className="text-xs text-muted">
                          {v.processing_state === "generation_limited"
                            ? "Resumes after"
                            : "Retries after"}{" "}
                          {formatKolkataDateTime(v.next_retry_at)}.
                        </p>
                      )}
                      {v.status_reason && v.processing_state !== "generation_limited" && (
                        <p className="text-xs text-amber-700 dark:text-amber-300">
                          Reason: {v.status_reason}
                        </p>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-1.5 lg:justify-end">
                    {comments.length > 0 && (
                      <Link
                        href={`/queue?video=${v.id}`}
                        className={buttonVariants({ variant: "primary", size: "sm" })}
                      >
                        Review Drafts
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Link>
                    )}
                    <a
                      href={v.video_url}
                      target="_blank"
                      rel="noreferrer"
                      className={buttonVariants({ variant: "outline", size: "sm" })}
                    >
                      Open video
                      <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  </div>
                </article>
              );
            })}
          </div>
        </Card>
      )}
    </div>
  );
}
