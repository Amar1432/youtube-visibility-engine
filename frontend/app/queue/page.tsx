"use client";

import { useEffect, useState } from "react";
import { ExternalLink, ThumbsUp } from "lucide-react";
import {
  apiFetch,
  CommentGroup,
  CommentItem,
  PublishingSettings,
} from "@/lib/api";
import { Badge, Button, Card, Input } from "@/components/ui";
import { formatKolkataDateTime } from "@/lib/utils";

interface PublishPreview {
  confirmation: string;
  text: string;
  youtube_video_id: string;
  video_title: string | null;
  posting_channel_id: string;
  posting_channel_name: string;
}

function commentTone(state: string) {
  if (state === "approved" || state === "posted") return "success" as const;
  if (state === "scheduled" || state === "publishing") return "warning" as const;
  if (state === "failed" || state === "uncertain") return "danger" as const;
  return "neutral" as const;
}

export default function QueuePage() {
  const [groups, setGroups] = useState<CommentGroup[]>([]);
  const [pubSettings, setPubSettings] = useState<PublishingSettings | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editText, setEditText] = useState("");

  const [preview, setPreview] = useState<
    (PublishPreview & { commentId: number }) | null
  >(null);
  const [delaySeconds, setDelaySeconds] = useState(60);

  const [recoveryCommentId, setRecoveryCommentId] = useState<number | null>(
    null,
  );
  const [recoveryYtId, setRecoveryYtId] = useState("");
  const [customTexts, setCustomTexts] = useState<Record<number, string>>({});
  const [likingVideoId, setLikingVideoId] = useState<number | null>(null);
  const [likedVideoIds, setLikedVideoIds] = useState<Record<number, boolean>>({});

  async function handleLikeVideo(videoId: number) {
    setLikingVideoId(videoId);
    setError(null);
    try {
      await apiFetch(`/api/videos/${videoId}/like`, { method: "POST" });
      setLikedVideoIds((prev) => ({ ...prev, [videoId]: true }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to like video");
    } finally {
      setLikingVideoId(null);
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
      await loadQueue();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to add custom comment",
      );
    }
  }

  async function loadQueue() {
    setLoading(true);
    try {
      const [data, settings] = await Promise.all([
        apiFetch<CommentGroup[]>("/api/comments"),
        apiFetch<PublishingSettings>("/api/settings"),
      ]);
      setGroups(data);
      setPubSettings(settings);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load queue");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadQueue();
  }, []);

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
      await loadQueue();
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
      setDelaySeconds(pubSettings?.publish_delay_seconds ?? 60);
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
          delay_seconds: delaySeconds,
          confirmation: preview.confirmation,
        }),
      });
      setPreview(null);
      await loadQueue();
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
          youtube_comment_id:
            outcome === "verified_posted" ? recoveryYtId : undefined,
        }),
      });
      setRecoveryCommentId(null);
      setRecoveryYtId("");
      await loadQueue();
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
      await loadQueue();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save edit");
    } finally {
      setBusyId(null);
    }
  }

  const canPublish = Boolean(
    pubSettings?.connected && pubSettings?.publishing_enabled,
  );

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          Approval Queue
        </h1>
        <p className="text-sm text-muted">
          Review ranked comment alternatives grouped by video. Approval saves a
          decision; only an explicit Publish confirmation authorizes a YouTube
          write.
        </p>
      </div>

      {error && (
        <Card className="border-red-500/40 p-4 text-sm text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <p className="text-sm text-muted">Loading queue...</p>
      ) : groups.length === 0 ? (
        <Card className="p-6 text-sm text-muted">
          No drafts awaiting review.
        </Card>
      ) : (
        <div className="space-y-6">
          {groups.map((group) => (
            <Card key={group.video_id} className="p-5 space-y-4">
              <div className="flex flex-col gap-2 border-b border-border pb-4 sm:flex-row sm:items-start sm:justify-between">
                <div className="space-y-1">
                  <h2 className="text-lg font-semibold">
                    {group.title || group.youtube_video_id}
                  </h2>
                  <p className="text-xs text-muted">
                    {group.channel_name} · Published{" "}
                    {formatKolkataDateTime(group.published_at)} · Views:{" "}
                    {group.view_count !== null
                      ? group.view_count.toLocaleString()
                      : "Unavailable"}
                  </p>
                  {group.context_json?.topic && (
                    <p className="text-xs text-muted">
                      Topic: {group.context_json.topic}
                      {group.context_json.content_style
                        ? ` · Style: ${group.context_json.content_style}`
                        : ""}
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <Button
                    variant="outline"
                    disabled={likingVideoId === group.video_id || !pubSettings?.connected}
                    onClick={() => handleLikeVideo(group.video_id)}
                  >
                    <ThumbsUp className="h-3.5 w-3.5" />
                    {likedVideoIds[group.video_id]
                      ? "Liked"
                      : likingVideoId === group.video_id
                        ? "Liking..."
                        : "Like"}
                  </Button>
                  <a
                    href={group.video_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-xs font-medium underline underline-offset-4"
                  >
                    Open video
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                </div>
              </div>

              <div className="space-y-3">
                {group.comments.map((c) => {
                  const isEditing = editingId === c.id;
                  const confirmation =
                    preview?.commentId === c.id && c.state === "approved" ? preview : null;
                  const isRecovering = recoveryCommentId === c.id;
                  const isBusy = busyId === c.id;
                  const isLocked = [
                    "scheduled",
                    "publishing",
                    "uncertain",
                    "posted",
                  ].includes(c.state);

                  return (
                    <div
                      key={c.id}
                      className="rounded-lg border border-border bg-surface-muted/40 p-4 space-y-3"
                    >
                      <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
                        <div className="flex-1 space-y-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge>{c.tone}</Badge>
                            <Badge tone={commentTone(c.state)}>{c.state}</Badge>
                            <span className="text-xs font-medium">
                              Score {c.rank_score}/100 (AI estimate)
                            </span>
                            <span className="text-xs text-muted">
                              Created {formatKolkataDateTime(c.created_at)}
                            </span>
                          </div>

                          {isEditing ? (
                            <div className="space-y-2">
                              <textarea
                                className="w-full rounded-lg border border-border bg-surface p-2.5 text-sm text-foreground"
                                rows={3}
                                value={editText}
                                onChange={(e) => setEditText(e.target.value)}
                              />
                              <div className="flex gap-2">
                                <Button
                                  disabled={isBusy}
                                  onClick={() => handleSaveEdit(c.id)}
                                >
                                  Save edit
                                </Button>
                                <Button
                                  variant="outline"
                                  onClick={() => setEditingId(null)}
                                >
                                  Cancel
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <p className="text-sm leading-relaxed">{c.text}</p>
                          )}

                          {c.state === "scheduled" && (
                            <p className="text-xs text-amber-700 dark:text-amber-300">
                              Scheduled for {formatKolkataDateTime(c.due_at)} as{" "}
                              {c.posting_identity}
                            </p>
                          )}

                          {c.state === "posted" && (
                            <p className="text-xs text-emerald-700 dark:text-emerald-300">
                              Posted {formatKolkataDateTime(c.posted_at)} · ID:{" "}
                              <span className="font-mono">
                                {c.youtube_comment_id}
                              </span>
                            </p>
                          )}

                          {c.replies && c.replies.length > 0 && (
                            <div className="mt-2 space-y-2 rounded-lg border border-border bg-surface p-3">
                              <p className="text-xs font-medium text-muted">
                                Replies ({c.replies.length})
                              </p>
                              {c.replies.map((reply) => (
                                <div
                                  key={reply.id}
                                  className="border-l-2 border-emerald-500/50 pl-3 text-xs space-y-0.5"
                                >
                                  <div className="flex flex-wrap items-center gap-2 text-muted">
                                    <span className="font-medium text-foreground">
                                      {reply.author_display_name}
                                    </span>
                                    {reply.published_at && (
                                      <span>
                                        {formatKolkataDateTime(
                                          reply.published_at,
                                        )}
                                      </span>
                                    )}
                                    <a
                                      href={`https://www.youtube.com/watch?v=${group.youtube_video_id}&lc=${reply.youtube_reply_id}`}
                                      target="_blank"
                                      rel="noreferrer"
                                      className="underline underline-offset-2"
                                    >
                                      View on YouTube
                                    </a>
                                  </div>
                                  <p className="text-sm text-foreground">
                                    {reply.text}
                                  </p>
                                </div>
                              ))}
                            </div>
                          )}

                          {c.last_error && (
                            <p className="text-xs text-red-600 dark:text-red-400">
                              {c.last_error}
                            </p>
                          )}
                        </div>

                        {!isEditing && (
                          <div className="flex flex-wrap gap-2 md:shrink-0">
                            {c.state === "pending_review" && (
                              <Button
                                disabled={isBusy}
                                onClick={() => handleAction(c.id, "approve")}
                              >
                                Approve
                              </Button>
                            )}
                            {c.state === "approved" && (
                              <Button
                                disabled={isBusy || !canPublish}
                                title={
                                  canPublish
                                    ? "Schedule publish"
                                    : "Connect & enable YouTube publishing in Settings first"
                                }
                                onClick={() => handlePreviewPublish(c.id)}
                              >
                                Publish
                              </Button>
                            )}
                            {c.state === "scheduled" && (
                              <Button
                                variant="outline"
                                disabled={isBusy}
                                onClick={() => handleAction(c.id, "cancel")}
                              >
                                Cancel scheduled
                              </Button>
                            )}
                            {c.state === "uncertain" && (
                              <Button
                                variant="outline"
                                disabled={isBusy}
                                onClick={() => setRecoveryCommentId(c.id)}
                              >
                                Resolve uncertain
                              </Button>
                            )}
                            {!isLocked && (
                              <>
                                <Button
                                  variant="outline"
                                  disabled={isBusy}
                                  onClick={() => {
                                    setEditingId(c.id);
                                    setEditText(c.text);
                                  }}
                                >
                                  Edit
                                </Button>
                                <Button
                                  variant="outline"
                                  disabled={isBusy}
                                  onClick={() =>
                                    handleAction(c.id, "regenerate")
                                  }
                                >
                                  Regenerate
                                </Button>
                                <Button
                                  variant="danger"
                                  disabled={isBusy}
                                  onClick={() => handleAction(c.id, "reject")}
                                >
                                  Reject
                                </Button>
                              </>
                            )}
                          </div>
                        )}
                      </div>

                      {confirmation && (
                        <div className="rounded-lg border border-border bg-surface p-4 space-y-3">
                          <p className="text-xs font-semibold uppercase tracking-wider text-muted">
                            Confirm YouTube Publish
                          </p>
                          <p className="text-sm">
                            <strong>Video:</strong>{" "}
                            <a
                              href={`https://www.youtube.com/watch?v=${confirmation.youtube_video_id}`}
                              target="_blank"
                              rel="noreferrer"
                              className="underline underline-offset-4"
                            >
                              {confirmation.video_title || confirmation.youtube_video_id}
                            </a>
                          </p>
                          <p className="text-sm">
                            <strong>Posting as:</strong>{" "}
                            {confirmation.posting_channel_name} ({confirmation.posting_channel_id})
                          </p>
                          <p className="whitespace-pre-wrap text-sm">
                            <strong>Exact text:</strong> {confirmation.text}
                          </p>
                          <div className="flex flex-wrap items-center gap-3">
                            <label className="text-xs text-muted">
                              Delay (30–300s):
                            </label>
                            <Input
                              type="number"
                              min={30}
                              max={300}
                              value={delaySeconds}
                              onChange={(e) =>
                                setDelaySeconds(Number(e.target.value))
                              }
                              className="w-28"
                            />
                            <Button
                              disabled={isBusy || !Number.isInteger(delaySeconds) || delaySeconds < 30 || delaySeconds > 300}
                              onClick={() => handleConfirmPublish(c.id)}
                            >
                              Confirm & Schedule
                            </Button>
                            <Button
                              variant="outline"
                              onClick={() => setPreview(null)}
                            >
                              Cancel
                            </Button>
                          </div>
                        </div>
                      )}

                      {isRecovering && (
                        <div className="rounded-lg border border-red-500/40 bg-surface p-4 space-y-3">
                          <p className="text-xs font-semibold uppercase tracking-wider text-red-600 dark:text-red-400">
                            Manual Recovery for Uncertain Send
                          </p>
                          <p className="text-xs text-muted">
                            Check {c.posting_identity || c.posting_channel_id || "the original posting channel"} on this video before resolving.
                          </p>
                          <div className="flex flex-wrap items-center gap-2">
                            <Input
                              placeholder="YouTube Comment ID (if verified on YouTube)"
                              value={recoveryYtId}
                              onChange={(e) => setRecoveryYtId(e.target.value)}
                              className="max-w-xs"
                            />
                            <Button
                              disabled={isBusy || !recoveryYtId.trim()}
                              onClick={() =>
                                handleRecover(c.id, "verified_posted")
                              }
                            >
                              Record Verified Post
                            </Button>
                            <Button
                              variant="outline"
                              disabled={isBusy}
                              onClick={() =>
                                handleRecover(c.id, "confirmed_not_sent")
                              }
                            >
                              Confirmed Not Sent
                            </Button>
                            <Button
                              variant="outline"
                              disabled={isBusy}
                              onClick={() =>
                                handleRecover(c.id, "inconclusive")
                              }
                            >
                              Keep Blocked (Inconclusive)
                            </Button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              <div className="flex flex-col gap-2 border-t border-border pt-3 sm:flex-row">
                <Input
                  placeholder="Write a custom comment for this video..."
                  value={customTexts[group.video_id] ?? ""}
                  onChange={(e) =>
                    setCustomTexts((prev) => ({
                      ...prev,
                      [group.video_id]: e.target.value,
                    }))
                  }
                />
                <Button
                  variant="outline"
                  className="shrink-0"
                  disabled={!(customTexts[group.video_id] ?? "").trim()}
                  onClick={() => handleAddCustomComment(group.video_id)}
                >
                  Add custom comment
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
