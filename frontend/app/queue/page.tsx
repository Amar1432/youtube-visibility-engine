"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  ChevronDown,
  ChevronUp,
  ChevronsUpDown,
  Play,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { QueueVideoCard, type PublishPreview } from "@/components/queue-video-card";
import { useToast } from "@/components/toast-provider";
import { Badge, Button, Card, Input, Select } from "@/components/ui";
import {
  apiFetch,
  CommentGroup,
  CommentItem,
  CommentReplyItem,
  PublishingSettings,
} from "@/lib/api";

type StateFilter =
  | "all"
  | "pending_review"
  | "approved"
  | "scheduled"
  | "attention"
  | "posted";

interface ChannelBucket {
  channelId: number;
  channelName: string;
  groups: CommentGroup[];
  pendingCount: number;
  approvedCount: number;
}

function matchesStateFilter(comment: CommentItem, filter: StateFilter): boolean {
  if (filter === "all") return true;
  if (filter === "attention") {
    return comment.state === "uncertain" || comment.state === "failed";
  }
  if (filter === "scheduled") {
    return comment.state === "scheduled" || comment.state === "publishing";
  }
  return comment.state === filter;
}

function matchesSearch(group: CommentGroup, query: string): boolean {
  if (!query) return true;
  const hay = [
    group.title,
    group.youtube_video_id,
    group.channel_name,
    group.context_json?.topic,
    group.context_json?.content_style,
    ...group.comments.map((c) => c.text),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return hay.includes(query);
}

function matchesVideoFilter(group: CommentGroup, videoFilter: string): boolean {
  if (!videoFilter || videoFilter === "all") return true;
  return String(group.video_id) === videoFilter || group.youtube_video_id === videoFilter;
}

function QueueContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedVideo = searchParams.get("video")?.trim() ?? "";
  const attemptedVideoFallbackRef = useRef<Set<string>>(new Set());
  const clearDialogRef = useRef<HTMLDialogElement>(null);
  const toast = useToast();

  const [groups, setGroups] = useState<CommentGroup[]>([]);
  const [pubSettings, setPubSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [clearModalOpen, setClearModalOpen] = useState(false);
  const [clearing, setClearing] = useState(false);

  const [selectedChannelId, setSelectedChannelId] = useState<number | "all">("all");
  const [stateFilter, setStateFilter] = useState<StateFilter>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [channelExpanded, setChannelExpanded] = useState<Record<number, boolean>>({});

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editText, setEditText] = useState("");
  const [preview, setPreview] = useState<(PublishPreview & { commentId: number }) | null>(null);
  const [delaySeconds, setDelaySeconds] = useState("60");
  const [recoveryCommentId, setRecoveryCommentId] = useState<number | null>(null);
  const [recoveryYtId, setRecoveryYtId] = useState("");
  const [customTexts, setCustomTexts] = useState<Record<number, string>>({});

  const loadQueue = useCallback(async (targetVideo?: string) => {
    setLoading(true);
    try {
      const [data, settings] = await Promise.all([
        apiFetch<CommentGroup[]>("/api/comments?limit=100"),
        apiFetch<PublishingSettings>("/api/settings"),
      ]);
      let merged = data;
      const trimmed = targetVideo?.trim() ?? "";
      if (
        trimmed &&
        /^\d+$/.test(trimmed) &&
        !data.some((g) => String(g.video_id) === trimmed)
      ) {
        attemptedVideoFallbackRef.current.add(trimmed);
        const extra = await apiFetch<CommentGroup[]>(
          `/api/comments?video_id=${encodeURIComponent(trimmed)}`,
        );
        if (extra.length > 0) {
          merged = [
            ...data,
            ...extra.filter((g) => !data.some((d) => d.video_id === g.video_id)),
          ];
        }
      }
      setGroups(merged);
      setPubSettings(settings);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load queue");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadQueue(requestedVideo);
    // Initial load covers the active ?video param; later URL changes use the fallback effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadQueue]);

  useEffect(() => {
    if (
      loading ||
      !requestedVideo ||
      !/^\d+$/.test(requestedVideo) ||
      groups.some((g) => String(g.video_id) === requestedVideo) ||
      attemptedVideoFallbackRef.current.has(requestedVideo)
    ) {
      return;
    }
    attemptedVideoFallbackRef.current.add(requestedVideo);
    let cancelled = false;
    apiFetch<CommentGroup[]>(`/api/comments?video_id=${encodeURIComponent(requestedVideo)}`)
      .then((extra) => {
        if (cancelled || extra.length === 0) return;
        setGroups((prev) => {
          const existingIds = new Set(prev.map((g) => g.video_id));
          const additions = extra.filter((g) => !existingIds.has(g.video_id));
          return additions.length > 0 ? [...prev, ...additions] : prev;
        });
      })
      .catch(() => {
        // Keep current list and show the empty-filter state if fallback lookup fails.
      });
    return () => {
      cancelled = true;
    };
  }, [groups, loading, requestedVideo]);

  function setVideoFilter(nextVideo: string) {
    const params = new URLSearchParams(searchParams.toString());
    if (!nextVideo || nextVideo === "all") {
      params.delete("video");
    } else {
      params.set("video", nextVideo);
    }
    const qs = params.toString();
    router.replace(qs ? `/queue?${qs}` : "/queue", { scroll: false });
  }

  useEffect(() => {
    const dialog = clearDialogRef.current;
    if (!dialog) return;
    if (clearModalOpen && !dialog.open) {
      dialog.showModal();
    } else if (!clearModalOpen && dialog.open) {
      dialog.close();
    }
  }, [clearModalOpen]);

  async function handleClearQueue() {
    setClearing(true);
    setError(null);
    try {
      const res = await toast.track(
        apiFetch<{ cleared: number }>("/api/comments/clear", { method: "POST" }),
        {
          pending: "Clearing approval queue...",
          success: (r) => `Cleared ${r.cleared} draft${r.cleared === 1 ? "" : "s"} from queue.`,
          error: (err) => (err instanceof Error ? err.message : "Failed to clear queue"),
        },
      );
      void res;
      setClearModalOpen(false);
      setPreview(null);
      setEditingId(null);
      await loadQueue(requestedVideo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to clear queue");
    } finally {
      setClearing(false);
    }
  }

  async function handleAddCustomComment(videoId: number) {
    const text = (customTexts[videoId] ?? "").trim();
    if (!text) return;
    setError(null);
    try {
      await toast.track(
        apiFetch<CommentItem>("/api/comments/custom", {
          method: "POST",
          body: JSON.stringify({ video_id: videoId, text }),
        }),
        {
          pending: "Saving custom comment...",
          success: "Custom comment added.",
          error: (err) => (err instanceof Error ? err.message : "Failed to add custom comment"),
        },
      );
      setCustomTexts((prev) => ({ ...prev, [videoId]: "" }));
      await loadQueue(requestedVideo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add custom comment");
    }
  }

  async function handleAction(
    commentId: number,
    action: "approve" | "reject" | "regenerate" | "cancel",
  ) {
    setBusyId(commentId);
    setError(null);
    const pendingLabels = {
      approve: "Approving draft...",
      reject: "Rejecting draft...",
      regenerate: "Regenerating draft...",
      cancel: "Cancelling scheduled post...",
    };
    const successLabels = {
      approve: "Draft approved.",
      reject: "Draft rejected.",
      regenerate: "Generated fresh draft.",
      cancel: "Scheduled post cancelled.",
    };
    try {
      await toast.track(
        apiFetch<CommentItem>(`/api/comments/${commentId}/${action}`, {
          method: "POST",
        }),
        {
          pending: pendingLabels[action],
          success: successLabels[action],
          error: (err) => (err instanceof Error ? err.message : `Failed to ${action}`),
        },
      );
      await loadQueue(requestedVideo);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to ${action}`);
    } finally {
      setBusyId(null);
    }
  }

  async function handlePreviewPublish(commentId: number) {
    setBusyId(commentId);
    setError(null);
    setPreview(null);
    try {
      const response = await toast.track(
        apiFetch<PublishPreview>(`/api/comments/${commentId}/publish-preview`),
        {
          pending: "Preparing publish preview...",
          success: "Publish preview ready.",
          error: (err) => (err instanceof Error ? err.message : "Failed to prepare publish"),
        },
      );
      setDelaySeconds(String(pubSettings?.publish_delay_seconds ?? 60));
      setPreview({ ...response, commentId });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to prepare publish");
    } finally {
      setBusyId(null);
    }
  }

  async function handleConfirmPublish(commentId: number) {
    if (preview?.commentId !== commentId) return;
    setBusyId(commentId);
    setError(null);
    try {
      await toast.track(
        apiFetch<CommentItem>(`/api/comments/${commentId}/publish`, {
          method: "POST",
          body: JSON.stringify({
            delay_seconds: Number(delaySeconds),
            confirmation: preview.confirmation,
          }),
        }),
        {
          pending: "Scheduling comment publish...",
          success: "Comment scheduled for publishing.",
          error: (err) => (err instanceof Error ? err.message : "Failed to schedule publish"),
        },
      );
      setPreview(null);
      await loadQueue(requestedVideo);
    } catch (err) {
      setPreview(null);
      setError(err instanceof Error ? err.message : "Failed to schedule publish");
    } finally {
      setBusyId(null);
    }
  }

  async function handleRecover(
    commentId: number,
    outcome: "verified_posted" | "confirmed_not_sent" | "inconclusive",
  ) {
    setBusyId(commentId);
    setError(null);
    try {
      await toast.track(
        apiFetch<CommentItem>(`/api/comments/${commentId}/recover`, {
          method: "POST",
          body: JSON.stringify({
            outcome,
            youtube_comment_id: outcome === "verified_posted" ? recoveryYtId : undefined,
          }),
        }),
        {
          pending: "Saving recovery decision...",
          success: "Recovery status recorded.",
          error: (err) => (err instanceof Error ? err.message : "Failed to recover send"),
        },
      );
      setRecoveryCommentId(null);
      setRecoveryYtId("");
      await loadQueue(requestedVideo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to recover send");
    } finally {
      setBusyId(null);
    }
  }

  async function handleSaveEdit(commentId: number) {
    setBusyId(commentId);
    setError(null);
    try {
      await toast.track(
        apiFetch<CommentItem>(`/api/comments/${commentId}`, {
          method: "PATCH",
          body: JSON.stringify({ text: editText }),
        }),
        {
          pending: "Saving comment edit...",
          success: "Comment edit saved.",
          error: (err) => (err instanceof Error ? err.message : "Failed to save edit"),
        },
      );
      setEditingId(null);
      await loadQueue(requestedVideo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save edit");
    } finally {
      setBusyId(null);
    }
  }

  function handleReplyPosted(commentId: number, reply: CommentReplyItem) {
    setGroups((prev) =>
      prev.map((group) => ({
        ...group,
        comments: group.comments.map((c) => {
          if (c.id !== commentId) return c;
          const existing = c.replies ?? [];
          if (existing.some((r) => r.id === reply.id)) return c;
          return { ...c, replies: [...existing, reply] };
        }),
      })),
    );
  }

  const allChannelBuckets = useMemo<ChannelBucket[]>(() => {
    const map = new Map<number, ChannelBucket>();
    for (const group of groups) {
      let bucket = map.get(group.channel_id);
      if (!bucket) {
        bucket = {
          channelId: group.channel_id,
          channelName: group.channel_name,
          groups: [],
          pendingCount: 0,
          approvedCount: 0,
        };
        map.set(group.channel_id, bucket);
      }
      bucket.groups.push(group);
      for (const c of group.comments) {
        if (c.state === "pending_review") bucket.pendingCount += 1;
        else if (c.state === "approved") bucket.approvedCount += 1;
      }
    }
    return Array.from(map.values());
  }, [groups]);

  const totalPending = useMemo(
    () => allChannelBuckets.reduce((acc, b) => acc + b.pendingCount, 0),
    [allChannelBuckets],
  );
  const totalApproved = useMemo(
    () => allChannelBuckets.reduce((acc, b) => acc + b.approvedCount, 0),
    [allChannelBuckets],
  );

  const activeChannelId =
    selectedChannelId !== "all" &&
    !allChannelBuckets.some((bucket) => bucket.channelId === selectedChannelId)
      ? "all"
      : selectedChannelId;

  const normalizedSearch = searchQuery.trim().toLowerCase();
  const hasVideoFilter = Boolean(requestedVideo);

  const matchedVideoGroup = useMemo(
    () =>
      requestedVideo
        ? groups.find((group) => matchesVideoFilter(group, requestedVideo))
        : undefined,
    [groups, requestedVideo],
  );

  const channelScopedGroups = useMemo(() => {
    if (activeChannelId === "all") return groups;
    return groups.filter((group) => group.channel_id === activeChannelId);
  }, [groups, activeChannelId]);

  const videoSelectValue = !requestedVideo
    ? "all"
    : matchedVideoGroup
      ? String(matchedVideoGroup.video_id)
      : "__unavailable__";

  function handleChannelSelect(channelId: number | "all") {
    setSelectedChannelId(channelId);
    if (
      channelId !== "all" &&
      requestedVideo &&
      (!matchedVideoGroup || matchedVideoGroup.channel_id !== channelId)
    ) {
      setVideoFilter("all");
    }
  }

  const visibleBuckets = useMemo<ChannelBucket[]>(() => {
    return allChannelBuckets
      .filter((bucket) => activeChannelId === "all" || bucket.channelId === activeChannelId)
      .map((bucket) => {
        const filteredGroups = bucket.groups
          .filter((group) => matchesVideoFilter(group, requestedVideo))
          .filter((group) => matchesSearch(group, normalizedSearch))
          .map((group) =>
            stateFilter === "all"
              ? group
              : {
                  ...group,
                  comments: group.comments.filter((c) => matchesStateFilter(c, stateFilter)),
                },
          )
          .filter((group) => group.comments.length > 0);
        return { ...bucket, groups: filteredGroups };
      })
      .filter((bucket) => bucket.groups.length > 0);
  }, [allChannelBuckets, activeChannelId, requestedVideo, stateFilter, normalizedSearch]);

  const isFilteredView =
    activeChannelId !== "all" ||
    hasVideoFilter ||
    Boolean(normalizedSearch) ||
    stateFilter !== "all";

  function isBucketExpanded(bucket: ChannelBucket, index: number): boolean {
    if (isFilteredView) {
      return channelExpanded[bucket.channelId] ?? true;
    }
    return channelExpanded[bucket.channelId] ?? index === 0;
  }

  const anyChannelExpanded = visibleBuckets.some((bucket, idx) =>
    isBucketExpanded(bucket, idx),
  );

  function toggleAllChannels() {
    const nextExpanded = !anyChannelExpanded;
    setChannelExpanded((prev) => {
      const next = { ...prev };
      for (const bucket of visibleBuckets) {
        next[bucket.channelId] = nextExpanded;
      }
      return next;
    });
  }

  const canPublish = Boolean(pubSettings?.connected && pubSettings?.publishing_enabled);

  return (
    <div className="space-y-4">
      <header className="flex flex-col justify-between gap-4 pb-1 lg:flex-row lg:items-end">
        <div className="max-w-2xl space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">
              Approval Queue
            </h1>
            {totalPending > 0 && (
              <Badge tone="warning" className="rounded-full px-2">
                {totalPending} pending
              </Badge>
            )}
          </div>
          <p className="text-[13px] text-muted text-pretty">
            Review ranked comment alternatives grouped by channel and video. Approval saves a
            decision; only an explicit Publish confirmation authorizes a YouTube write.
          </p>
        </div>

        <div className="grid shrink-0 grid-cols-3 gap-2">
          <Card className="flex min-w-0 flex-col gap-0.5 px-2.5 py-2 sm:px-3">
            <span className="truncate text-xs font-medium text-muted">Channels</span>
            <p className="text-lg font-semibold leading-6 tabular-nums">
              {allChannelBuckets.length}
            </p>
          </Card>
          <Card className="flex min-w-0 flex-col gap-0.5 px-2.5 py-2 sm:px-3">
            <div className="inline-flex min-w-0 items-center gap-1.5">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" />
              <span className="truncate text-xs font-medium text-muted">Pending</span>
            </div>
            <p className="text-lg font-semibold leading-6 tabular-nums">{totalPending}</p>
          </Card>
          <Card className="flex min-w-0 flex-col gap-0.5 px-2.5 py-2 sm:px-3">
            <div className="inline-flex min-w-0 items-center gap-1.5">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
              <span className="truncate text-xs font-medium text-muted">Approved</span>
            </div>
            <p className="text-lg font-semibold leading-6 tabular-nums">{totalApproved}</p>
          </Card>
        </div>
      </header>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <p className="text-[13px] text-muted">Loading queue...</p>
      ) : groups.length === 0 ? (
        <Card className="flex flex-wrap items-center justify-between gap-3 p-5 text-[13px] text-muted">
          <span>
            {hasVideoFilter
              ? "No active drafts found for the selected video."
              : "No drafts awaiting review."}
          </span>
          {hasVideoFilter && (
            <Button type="button" variant="outline" size="sm" onClick={() => setVideoFilter("all")}>
              <X className="h-3.5 w-3.5" />
              Show all videos
            </Button>
          )}
        </Card>
      ) : (
        <div className="space-y-4">
          <Card className="flex flex-col justify-between gap-2 p-2.5 lg:flex-row lg:items-center">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
              <Select
                id="queue-channel-filter"
                aria-label="Filter by channel"
                value={activeChannelId === "all" ? "all" : String(activeChannelId)}
                onChange={(e) => {
                  const val = e.target.value;
                  handleChannelSelect(val === "all" ? "all" : Number(val));
                }}
                className="w-full sm:w-44"
              >
                <option value="all">All channels ({allChannelBuckets.length})</option>
                {allChannelBuckets.map((bucket) => (
                  <option key={bucket.channelId} value={String(bucket.channelId)}>
                    {bucket.channelName} ({bucket.groups.length})
                  </option>
                ))}
              </Select>

              <div className="relative w-full min-w-0 sm:w-52">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
                <Input
                  id="queue-search"
                  aria-label="Search videos or comments"
                  placeholder="Search videos or comments..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="pl-8"
                />
              </div>

              <Select
                id="queue-video-filter"
                aria-label="Filter by video"
                value={videoSelectValue}
                onChange={(e) => setVideoFilter(e.target.value)}
                className="w-full sm:w-52"
              >
                <option value="all">All videos ({channelScopedGroups.length})</option>
                {hasVideoFilter && !matchedVideoGroup && (
                  <option value="__unavailable__" disabled>
                    Selected video (not in queue)
                  </option>
                )}
                {channelScopedGroups.map((group) => (
                  <option key={group.video_id} value={String(group.video_id)}>
                    {group.title || group.youtube_video_id}
                  </option>
                ))}
              </Select>

              <Select
                id="queue-state-filter"
                aria-label="Filter drafts by state"
                value={stateFilter}
                onChange={(e) => setStateFilter(e.target.value as StateFilter)}
                className="flex-1 sm:w-40 sm:flex-none"
              >
                <option value="all">All draft states</option>
                <option value="pending_review">Needs review</option>
                <option value="approved">Approved</option>
                <option value="scheduled">Scheduled</option>
                <option value="attention">Uncertain / Failed</option>
                <option value="posted">Posted</option>
              </Select>

              {hasVideoFilter && (
                <Button
                  type="button"
                  variant="outline"
                  size="default"
                  onClick={() => setVideoFilter("all")}
                >
                  <X className="h-3.5 w-3.5" />
                  Show all videos
                </Button>
              )}
            </div>

            <div className="flex shrink-0 items-center justify-end gap-2">
              {!hasVideoFilter && visibleBuckets.length > 0 && (
                <Button
                  type="button"
                  variant="outline"
                  size="default"
                  onClick={toggleAllChannels}
                >
                  <ChevronsUpDown className="h-3.5 w-3.5" />
                  {anyChannelExpanded ? "Collapse all" : "Expand all"}
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                size="default"
                disabled={clearing || busyId !== null}
                className="border-red-500/40 bg-red-500/10 text-red-600 hover:bg-red-500/20 dark:text-red-400"
                onClick={() => setClearModalOpen(true)}
              >
                <Trash2 className="h-3.5 w-3.5" />
                {clearing ? "Clearing..." : "Clear queue"}
              </Button>
            </div>
          </Card>

          {visibleBuckets.length === 0 ? (
            <Card className="flex flex-wrap items-center justify-between gap-3 p-5 text-[13px] text-muted">
              <span>
                No drafts match the selected channel, video, search, or state filter.
              </span>
              {hasVideoFilter && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setVideoFilter("all")}
                >
                  <X className="h-3.5 w-3.5" />
                  Show all videos
                </Button>
              )}
            </Card>
          ) : (
            <Card className="flex flex-col divide-y divide-border overflow-hidden">
              {visibleBuckets.map((bucket, index) => {
                const isExpanded = isBucketExpanded(bucket, index);
                return (
                  <section key={bucket.channelId} className="flex flex-col">
                    <div
                      className={
                        isExpanded
                          ? "flex flex-wrap items-center justify-between gap-2 bg-surface-muted/40 px-3.5 py-2.5"
                          : "flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 transition-colors hover:bg-surface-muted/30"
                      }
                    >
                      <button
                        type="button"
                        onClick={() =>
                          setChannelExpanded((prev) => ({
                            ...prev,
                            [bucket.channelId]: !isExpanded,
                          }))
                        }
                        className="inline-flex min-w-0 items-center gap-2 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                        aria-expanded={isExpanded}
                      >
                        <span
                          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-red-600 text-white"
                          aria-hidden="true"
                        >
                          <Play className="h-3 w-3 fill-current" />
                        </span>
                        <h2 className="truncate text-sm font-semibold">{bucket.channelName}</h2>
                        <span className="whitespace-nowrap text-xs font-medium text-muted">
                          · {bucket.groups.length}{" "}
                          {bucket.groups.length === 1 ? "video" : "videos"}
                        </span>
                      </button>

                      <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                        {bucket.pendingCount > 0 && (
                          <Badge tone="warning" className="rounded-full px-2 text-[11px]">
                            {bucket.pendingCount} pending
                          </Badge>
                        )}
                        {bucket.approvedCount > 0 && (
                          <Badge tone="success" className="rounded-full px-2 text-[11px]">
                            {bucket.approvedCount} approved
                          </Badge>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            setChannelExpanded((prev) => ({
                              ...prev,
                              [bucket.channelId]: !isExpanded,
                            }))
                          }
                          aria-label={
                            isExpanded
                              ? `Collapse ${bucket.channelName}`
                              : `Expand ${bucket.channelName}`
                          }
                          aria-expanded={isExpanded}
                          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                        >
                          {isExpanded ? (
                            <ChevronUp className="h-4 w-4" />
                          ) : (
                            <ChevronDown className="h-4 w-4" />
                          )}
                        </button>
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="divide-y divide-border border-t border-border">
                        {bucket.groups.map((group) => (
                          <QueueVideoCard
                            key={group.video_id}
                            group={group}
                            canPublish={canPublish}
                            postingChannelId={pubSettings?.posting_channel_id}
                            postingChannelName={pubSettings?.posting_channel_name}
                            busyId={busyId}
                            editingId={editingId}
                            editText={editText}
                            preview={preview}
                            delaySeconds={delaySeconds}
                            recoveryCommentId={recoveryCommentId}
                            recoveryYtId={recoveryYtId}
                            customText={customTexts[group.video_id] ?? ""}
                            onCustomTextChange={(value) =>
                              setCustomTexts((prev) => ({
                                ...prev,
                                [group.video_id]: value,
                              }))
                            }
                            onAddCustomComment={() => handleAddCustomComment(group.video_id)}
                            onAction={handleAction}
                            onStartEdit={(commentId, text) => {
                              setEditingId(commentId);
                              setEditText(text);
                            }}
                            onEditTextChange={setEditText}
                            onSaveEdit={handleSaveEdit}
                            onCancelEdit={() => setEditingId(null)}
                            onPreviewPublish={handlePreviewPublish}
                            onDelayChange={setDelaySeconds}
                            onConfirmPublish={handleConfirmPublish}
                            onCancelPreview={() => setPreview(null)}
                            onStartRecover={(commentId) => setRecoveryCommentId(commentId)}
                            onRecoveryYtIdChange={setRecoveryYtId}
                            onRecover={handleRecover}
                            onReplyPosted={handleReplyPosted}
                          />
                        ))}
                      </div>
                    )}
                  </section>
                );
              })}
            </Card>
          )}
        </div>
      )}

      <dialog
        ref={clearDialogRef}
        aria-labelledby="clear-queue-modal-title"
        onClose={() => setClearModalOpen(false)}
        onClick={(e) => {
          if (e.target === e.currentTarget && !clearing) setClearModalOpen(false);
        }}
        className="m-auto w-[calc(100%-2rem)] max-w-md rounded-lg border border-border bg-surface p-0 text-foreground shadow-xl backdrop:bg-black/60"
      >
        <div className="space-y-4 p-5">
          <div className="space-y-1.5">
            <h2 id="clear-queue-modal-title" className="text-[15px] font-semibold">
              Clear pending queue?
            </h2>
            <p className="text-[13px] leading-relaxed text-muted">
              This will reject all {totalPending + totalApproved} pending and approved comment
              drafts across your review queue (including drafts outside the current filters).
              Scheduled posts and history will remain untouched.
            </p>
          </div>
          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={clearing}
              onClick={() => setClearModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              loading={clearing}
              onClick={handleClearQueue}
            >
              {clearing ? "Clearing..." : "Clear pending items"}
            </Button>
          </div>
        </div>
      </dialog>
    </div>
  );
}

export default function QueuePage() {
  return (
    <Suspense fallback={<p className="text-[13px] text-muted">Loading queue...</p>}>
      <QueueContent />
    </Suspense>
  );
}
