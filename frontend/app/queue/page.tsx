"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ChevronDown, ChevronRight, ChevronsUpDown, Play, Search, X } from "lucide-react";
import { QueueVideoCard, type PublishPreview } from "@/components/queue-video-card";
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

  const [groups, setGroups] = useState<CommentGroup[]>([]);
  const [pubSettings, setPubSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);

  const [selectedChannelId, setSelectedChannelId] = useState<number | "all">("all");
  const [stateFilter, setStateFilter] = useState<StateFilter>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [collapsedChannels, setCollapsedChannels] = useState<Record<number, boolean>>({});
  const [collapsedVideos, setCollapsedVideos] = useState<Record<number, boolean>>({});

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

  async function handleClearQueue() {
    setClearing(true);
    setError(null);
    try {
      await apiFetch<{ cleared: number }>("/api/comments/clear", { method: "POST" });
      setConfirmClear(false);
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
      await apiFetch<CommentItem>("/api/comments/custom", {
        method: "POST",
        body: JSON.stringify({ video_id: videoId, text }),
      });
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
    try {
      await apiFetch<CommentItem>(`/api/comments/${commentId}/${action}`, {
        method: "POST",
      });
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
      const response = await apiFetch<PublishPreview>(
        `/api/comments/${commentId}/publish-preview`,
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
      await apiFetch<CommentItem>(`/api/comments/${commentId}/publish`, {
        method: "POST",
        body: JSON.stringify({
          delay_seconds: Number(delaySeconds),
          confirmation: preview.confirmation,
        }),
      });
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
      await apiFetch<CommentItem>(`/api/comments/${commentId}/recover`, {
        method: "POST",
        body: JSON.stringify({
          outcome,
          youtube_comment_id: outcome === "verified_posted" ? recoveryYtId : undefined,
        }),
      });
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
      await apiFetch<CommentItem>(`/api/comments/${commentId}`, {
        method: "PATCH",
        body: JSON.stringify({ text: editText }),
      });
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

  const visibleVideoIds = useMemo(
    () => visibleBuckets.flatMap((bucket) => bucket.groups.map((g) => g.video_id)),
    [visibleBuckets],
  );
  const allVideosCollapsed =
    visibleVideoIds.length > 0 && visibleVideoIds.every((id) => Boolean(collapsedVideos[id]));

  function toggleAllVideos() {
    const nextState = !allVideosCollapsed;
    setCollapsedVideos((prev) => {
      const copy = { ...prev };
      for (const id of visibleVideoIds) {
        copy[id] = nextState;
      }
      return copy;
    });
  }

  const canPublish = Boolean(pubSettings?.connected && pubSettings?.publishing_enabled);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">
              Approval Queue
            </h1>
            {totalPending > 0 && <Badge tone="warning">{totalPending} pending</Badge>}
          </div>
          <p className="text-[13px] text-muted">
            Review ranked comment alternatives grouped by channel and video. Approval saves a
            decision; only an explicit Publish confirmation authorizes a YouTube write.
          </p>
        </div>

        <div className="grid grid-cols-3 gap-2.5 sm:w-auto sm:shrink-0">
          <Card className="px-3.5 py-2.5">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted">
              <span className="h-1.5 w-1.5 rounded-full bg-zinc-400" />
              Channels
            </div>
            <p className="mt-1 text-lg font-semibold leading-none">
              {allChannelBuckets.length}
            </p>
          </Card>
          <Card className="px-3.5 py-2.5">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
              Pending Review
            </div>
            <p className="mt-1 text-lg font-semibold leading-none">{totalPending}</p>
          </Card>
          <Card className="px-3.5 py-2.5">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              Approved Drafts
            </div>
            <p className="mt-1 text-lg font-semibold leading-none">{totalApproved}</p>
          </Card>
        </div>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {!loading && groups.length > 0 && (
        <Card className="flex flex-wrap items-center justify-between gap-3 p-3.5">
          <p className="text-[13px] text-muted">
            {confirmClear
              ? "Reject all pending and approved drafts across all channels, including drafts outside the current filters? Scheduled posts and history will be kept."
              : "Clear pending and approved drafts from the queue."}
          </p>
          <div className="flex gap-2">
            {confirmClear && (
              <Button variant="outline" onClick={() => setConfirmClear(false)} disabled={clearing}>
                Cancel
              </Button>
            )}
            <Button
              variant={confirmClear ? "destructive" : "outline"}
              disabled={clearing || busyId !== null}
              onClick={() => confirmClear ? handleClearQueue() : setConfirmClear(true)}
            >
              {clearing ? "Clearing..." : confirmClear ? "Confirm clear" : "Clear queue"}
            </Button>
          </div>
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
          <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
            <div
              className="inline-flex flex-wrap gap-1 rounded-lg border border-border bg-surface-muted/60 p-1"
              role="group"
              aria-label="Filter by channel"
            >
              <Button
                type="button"
                size="sm"
                variant={activeChannelId === "all" ? "primary" : "ghost"}
                onClick={() => handleChannelSelect("all")}
              >
                All channels ({groups.length})
              </Button>
              {allChannelBuckets.map((bucket) => (
                <Button
                  key={bucket.channelId}
                  type="button"
                  size="sm"
                  variant={activeChannelId === bucket.channelId ? "primary" : "ghost"}
                  onClick={() => handleChannelSelect(bucket.channelId)}
                >
                  <span>{bucket.channelName}</span>
                  <span className="opacity-75">({bucket.groups.length})</span>
                </Button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[200px] flex-1 sm:flex-initial">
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
                className="w-56"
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
                className="w-40"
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
                  size="sm"
                  onClick={() => setVideoFilter("all")}
                >
                  <X className="h-3.5 w-3.5" />
                  Show all videos
                </Button>
              )}
              {!hasVideoFilter && visibleVideoIds.length > 0 && (
                <Button type="button" variant="outline" size="sm" onClick={toggleAllVideos}>
                  <ChevronsUpDown className="h-3.5 w-3.5" />
                  {allVideosCollapsed ? "Expand all" : "Collapse all"}
                </Button>
              )}
            </div>
          </div>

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
            <div className="space-y-4">
              {visibleBuckets.map((bucket) => {
                const isChannelCollapsed =
                  activeChannelId === "all" &&
                  !hasVideoFilter &&
                  Boolean(collapsedChannels[bucket.channelId]);
                return (
                  <Card key={bucket.channelId} className="overflow-hidden">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-muted/40 px-4 py-2.5">
                      <button
                        type="button"
                        onClick={() =>
                          setCollapsedChannels((prev) => ({
                            ...prev,
                            [bucket.channelId]: !isChannelCollapsed,
                          }))
                        }
                        className="inline-flex items-center gap-2 text-left text-sm font-semibold tracking-tight hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                        aria-expanded={!isChannelCollapsed}
                      >
                        <span className="inline-flex h-5 w-7 items-center justify-center rounded bg-red-600 text-white">
                          <Play className="h-2.5 w-2.5 fill-current" />
                        </span>
                        <span>{bucket.channelName}</span>
                      </button>

                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge>
                          {bucket.groups.length}{" "}
                          {bucket.groups.length === 1 ? "video" : "videos"}
                        </Badge>
                        {bucket.pendingCount > 0 && (
                          <Badge tone="warning">{bucket.pendingCount} pending</Badge>
                        )}
                        {bucket.approvedCount > 0 && (
                          <Badge tone="success">{bucket.approvedCount} approved</Badge>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            setCollapsedChannels((prev) => ({
                              ...prev,
                              [bucket.channelId]: !isChannelCollapsed,
                            }))
                          }
                          aria-label={isChannelCollapsed ? "Expand channel" : "Collapse channel"}
                          className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted hover:bg-surface-muted hover:text-foreground"
                        >
                          {isChannelCollapsed ? (
                            <ChevronRight className="h-4 w-4" />
                          ) : (
                            <ChevronDown className="h-4 w-4" />
                          )}
                        </button>
                      </div>
                    </div>

                    {!isChannelCollapsed && (
                      <div className="divide-y divide-border">
                        {bucket.groups.map((group) => (
                          <QueueVideoCard
                            key={group.video_id}
                            group={group}
                            collapsed={!hasVideoFilter && Boolean(collapsedVideos[group.video_id])}
                            onToggleCollapse={() =>
                              setCollapsedVideos((prev) => ({
                                ...prev,
                                [group.video_id]: !prev[group.video_id],
                              }))
                            }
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
                  </Card>
                );
              })}
            </div>
          )}
        </div>
      )}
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
