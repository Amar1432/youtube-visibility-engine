"use client";

import { useEffect, useState } from "react";
import { ExternalLink } from "lucide-react";
import { apiFetch, CommentGroup, CommentItem } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";
import { formatKolkataDateTime } from "@/lib/utils";

function commentTone(state: string) {
  if (state === "approved" || state === "posted") return "success" as const;
  if (state === "scheduled" || state === "publishing") return "warning" as const;
  if (state === "failed") return "danger" as const;
  return "neutral" as const;
}

export default function QueuePage() {
  const [groups, setGroups] = useState<CommentGroup[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editText, setEditText] = useState("");

  async function loadQueue() {
    setLoading(true);
    try {
      const data = await apiFetch<CommentGroup[]>("/api/comments");
      setGroups(data);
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
    action: "approve" | "reject" | "regenerate",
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

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          Approval Queue
        </h1>
        <p className="text-sm text-muted">
          Review ranked comment alternatives grouped by video. Approval saves a
          decision; zero YouTube writes occur without explicit publishing.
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
                <a
                  href={group.video_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 text-xs font-medium underline underline-offset-4"
                >
                  Open video
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              </div>

              <div className="space-y-3">
                {group.comments.map((c) => {
                  const isEditing = editingId === c.id;
                  const isBusy = busyId === c.id;
                  return (
                    <div
                      key={c.id}
                      className="rounded-lg border border-border bg-surface-muted/40 p-4"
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
                        </div>

                        {!isEditing && (
                          <div className="flex flex-wrap gap-2 md:shrink-0">
                            <Button
                              disabled={isBusy || c.state === "approved"}
                              onClick={() => handleAction(c.id, "approve")}
                            >
                              {c.state === "approved" ? "Approved" : "Approve"}
                            </Button>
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
                              onClick={() => handleAction(c.id, "regenerate")}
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
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
