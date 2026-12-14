"use client";

import Image from "next/image";
import { useState } from "react";
import {
  Check,
  ExternalLink,
  Pencil,
  Play,
  RefreshCw,
  Send,
  X,
} from "lucide-react";
import { CommentGroup, CommentReplyItem } from "@/lib/api";
import { CommentReplyThread } from "@/components/comment-reply-thread";
import { Badge, Button, Input, Label, Textarea } from "@/components/ui";
import { cn, formatKolkataDateTime } from "@/lib/utils";

export interface PublishPreview {
  confirmation: string;
  text: string;
  youtube_video_id: string;
  video_title: string | null;
  posting_channel_id: string;
  posting_channel_name: string;
}

interface QueueVideoCardProps {
  group: CommentGroup;
  canPublish: boolean;
  postingChannelId?: string | null;
  postingChannelName?: string | null;
  busyId: number | null;
  editingId: number | null;
  editText: string;
  preview: (PublishPreview & { commentId: number }) | null;
  delaySeconds: string;
  recoveryCommentId: number | null;
  recoveryYtId: string;
  customText: string;
  onCustomTextChange: (value: string) => void;
  onAddCustomComment: () => void;
  onAction: (
    commentId: number,
    action: "approve" | "reject" | "regenerate" | "cancel",
  ) => void;
  onStartEdit: (commentId: number, text: string) => void;
  onEditTextChange: (value: string) => void;
  onSaveEdit: (commentId: number) => void;
  onCancelEdit: () => void;
  onPreviewPublish: (commentId: number) => void;
  onDelayChange: (value: string) => void;
  onConfirmPublish: (commentId: number) => void;
  onCancelPreview: () => void;
  onStartRecover: (commentId: number) => void;
  onRecoveryYtIdChange: (value: string) => void;
  onRecover: (
    commentId: number,
    outcome: "verified_posted" | "confirmed_not_sent" | "inconclusive",
  ) => void;
  onReplyPosted: (commentId: number, reply: CommentReplyItem) => void;
}

function commentTone(state: string) {
  if (state === "approved" || state === "posted") return "success" as const;
  if (state === "pending_review" || state === "scheduled" || state === "publishing") {
    return "warning" as const;
  }
  if (state === "failed" || state === "uncertain") return "danger" as const;
  return "neutral" as const;
}

function commentCardAccent(state: string) {
  if (state === "approved" || state === "posted") {
    return "border-border border-l-emerald-500 bg-surface";
  }
  if (state === "pending_review" || state === "scheduled" || state === "publishing") {
    return "border-border border-l-amber-500 bg-surface";
  }
  if (state === "failed" || state === "uncertain") {
    return "border-red-500/35 border-l-red-500 bg-surface";
  }
  return "border-border border-l-border bg-surface";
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
    case "uncertain":
      return "Uncertain";
    case "failed":
      return "Failed";
    case "rejected":
      return "Rejected";
    default:
      return state;
  }
}

function summarizeStates(group: CommentGroup) {
  const counts = {
    pending: 0,
    approved: 0,
    scheduled: 0,
    attention: 0,
    posted: 0,
  };
  for (const comment of group.comments) {
    if (comment.state === "pending_review") counts.pending += 1;
    else if (comment.state === "approved") counts.approved += 1;
    else if (comment.state === "scheduled" || comment.state === "publishing") {
      counts.scheduled += 1;
    } else if (comment.state === "uncertain" || comment.state === "failed") {
      counts.attention += 1;
    } else if (comment.state === "posted") {
      counts.posted += 1;
    }
  }
  return counts;
}

function ScoreRing({ score, state }: { score: number; state: string }) {
  const clamped = Math.max(0, Math.min(100, score));
  const strokeClass =
    state === "approved" || state === "posted"
      ? "text-emerald-500"
      : state === "failed" || state === "uncertain"
        ? "text-red-500"
        : "text-amber-500";
  const r = 6;
  const c = 2 * Math.PI * r;
  const offset = c - (clamped / 100) * c;

  return (
    <svg className="h-4 w-4 -rotate-90 shrink-0" viewBox="0 0 16 16" aria-hidden="true">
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

export function QueueVideoCard({
  group,
  canPublish,
  postingChannelId,
  postingChannelName,
  busyId,
  editingId,
  editText,
  preview,
  delaySeconds,
  recoveryCommentId,
  recoveryYtId,
  customText,
  onCustomTextChange,
  onAddCustomComment,
  onAction,
  onStartEdit,
  onEditTextChange,
  onSaveEdit,
  onCancelEdit,
  onPreviewPublish,
  onDelayChange,
  onConfirmPublish,
  onCancelPreview,
  onStartRecover,
  onRecoveryYtIdChange,
  onRecover,
  onReplyPosted,
}: QueueVideoCardProps) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const summary = summarizeStates(group);
  const tags = [
    group.context_json?.content_style,
    ...(group.context_json?.key_points?.slice(0, 2) ?? []),
  ].filter((t): t is string => Boolean(t && t.trim()));

  return (
    <div className="space-y-4 p-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 flex-1 flex-col gap-3 sm:flex-row sm:items-center">
          <a
            href={group.video_url}
            target="_blank"
            rel="noreferrer"
            aria-label={`Watch ${group.title || group.youtube_video_id} on YouTube`}
            className="group relative aspect-video w-full shrink-0 overflow-hidden rounded-md border border-border bg-surface-muted sm:w-36"
          >
            {!thumbFailed ? (
              <Image
                src={`https://i.ytimg.com/vi/${group.youtube_video_id}/mqdefault.jpg`}
                alt={group.title || group.youtube_video_id}
                width={144}
                height={81}
                unoptimized
                onError={() => setThumbFailed(true)}
                className="h-full w-full object-cover transition-transform group-hover:scale-105"
              />
            ) : (
              <div className="flex h-full w-full items-center justify-center bg-surface-muted text-muted">
                <Play className="h-5 w-5" />
              </div>
            )}
            <span className="absolute inset-0 flex items-center justify-center bg-black/20 opacity-0 transition-opacity group-hover:opacity-100">
              <span className="flex h-7 w-7 items-center justify-center rounded-full bg-black/75 text-white">
                <Play className="h-3.5 w-3.5 fill-current" />
              </span>
            </span>
          </a>

          <div className="min-w-0 flex-1 space-y-1">
            <h3 className="text-[15px] font-semibold leading-snug">
              {group.title || group.youtube_video_id}
            </h3>
            <p className="text-xs text-muted tabular-nums">
              Published {formatKolkataDateTime(group.published_at)} ·{" "}
              {group.view_count !== null
                ? `${group.view_count.toLocaleString()} views`
                : "Views unavailable"}
              {group.context_json?.topic ? ` · Topic: ${group.context_json.topic}` : ""}
            </p>
            {tags.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {tags.map((tag) => (
                  <Badge key={tag} tone="neutral" className="rounded-full px-2">
                    {tag}
                  </Badge>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {summary.pending > 0 && (
            <Badge tone="warning" className="rounded-full px-2">
              {summary.pending} pending
            </Badge>
          )}
          {summary.approved > 0 && (
            <Badge tone="success" className="rounded-full px-2">
              {summary.approved} approved
            </Badge>
          )}
          {summary.scheduled > 0 && (
            <Badge tone="warning" className="rounded-full px-2">
              {summary.scheduled} scheduled
            </Badge>
          )}
          {summary.attention > 0 && (
            <Badge tone="danger" className="rounded-full px-2">
              {summary.attention} attention
            </Badge>
          )}
          {summary.posted > 0 && (
            <Badge tone="success" className="rounded-full px-2">
              {summary.posted} posted
            </Badge>
          )}
          <a
            href={group.video_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex h-7 items-center gap-1 rounded-md px-2.5 text-xs font-medium text-muted transition-colors hover:bg-surface-muted hover:text-foreground"
          >
            Open video
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </a>
        </div>
      </div>

      <div className="space-y-3">
        <p className="text-[11px] font-medium uppercase tracking-wider text-muted">
          Suggested comment alternatives
        </p>

        <div className="space-y-2.5">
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
              <article
                key={c.id}
                className={cn(
                  "flex flex-col gap-3 rounded-lg border border-l-[3px] p-4",
                  commentCardAccent(c.state),
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge className="rounded-full px-2 capitalize">{c.tone}</Badge>
                    <Badge tone={commentTone(c.state)} className="rounded-full px-2">
                      {formatStateLabel(c.state)}
                    </Badge>
                    <span className="ml-1 inline-flex items-center gap-1.5 font-mono text-xs text-foreground tabular-nums">
                      <ScoreRing score={c.rank_score} state={c.state} />
                      <span>{c.rank_score}/100 (AI estimate)</span>
                    </span>
                  </div>
                  <span className="font-mono text-xs text-muted tabular-nums">
                    Created {formatKolkataDateTime(c.created_at)}
                  </span>
                </div>

                  {isEditing ? (
                    <div className="space-y-2">
                      <Textarea
                        aria-label="Edit comment draft"
                        rows={3}
                        value={editText}
                        onChange={(e) => onEditTextChange(e.target.value)}
                      />
                      <div className="flex flex-wrap gap-1.5">
                        <Button
                          size="sm"
                          loading={isBusy}
                          onClick={() => onSaveEdit(c.id)}
                        >
                          {isBusy ? "Saving..." : "Save edit"}
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={onCancelEdit}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <p className="text-[13px] leading-relaxed">{c.text}</p>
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
                      <span className="font-mono">{c.youtube_comment_id}</span>
                    </p>
                  )}

                  <CommentReplyThread
                    commentId={c.id}
                    youtubeVideoId={group.youtube_video_id}
                    youtubeCommentId={c.youtube_comment_id}
                    commentState={c.state}
                    replies={c.replies}
                    postingChannelId={c.posting_channel_id ?? postingChannelId}
                    postingChannelName={postingChannelName}
                    canReply={canPublish}
                    onReplyPosted={(reply) => onReplyPosted(c.id, reply)}
                  />

                  {c.last_error && (
                    <p className="text-xs text-red-600 dark:text-red-400">
                      {c.last_error}
                    </p>
                  )}

                  {!isEditing && (
                    <div className="flex flex-wrap items-center justify-end gap-1.5 pt-0.5">
                      {c.state === "pending_review" && (
                        <Button
                          size="sm"
                          variant="primary"
                          loading={isBusy}
                          onClick={() => onAction(c.id, "approve")}
                        >
                          {!isBusy && <Check className="h-3.5 w-3.5" />}
                          Approve
                        </Button>
                      )}
                      {c.state === "approved" && (
                        <Button
                          size="sm"
                          loading={isBusy}
                          disabled={!canPublish}
                          className={
                            canPublish
                              ? "bg-emerald-600 text-white hover:bg-emerald-700 dark:bg-emerald-600 dark:text-white dark:hover:bg-emerald-500"
                              : undefined
                          }
                          title={
                            canPublish
                              ? "Schedule publish"
                              : "Connect & enable YouTube publishing in Settings first"
                          }
                          onClick={() => onPreviewPublish(c.id)}
                        >
                          {!isBusy && <Play className="h-3 w-3 fill-current" />}
                          Publish
                        </Button>
                      )}
                      {c.state === "scheduled" && (
                        <Button
                          variant="outline"
                          size="sm"
                          loading={isBusy}
                          onClick={() => onAction(c.id, "cancel")}
                        >
                          Cancel scheduled
                        </Button>
                      )}
                      {c.state === "uncertain" && (
                        <Button
                          variant="outline"
                          size="sm"
                          loading={isBusy}
                          onClick={() => onStartRecover(c.id)}
                        >
                          Resolve uncertain
                        </Button>
                      )}
                      {!isLocked && (
                        <>
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={isBusy}
                            onClick={() => onStartEdit(c.id, c.text)}
                          >
                            <Pencil className="h-3 w-3" />
                            Edit
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            loading={isBusy}
                            onClick={() => onAction(c.id, "regenerate")}
                          >
                            {!isBusy && <RefreshCw className="h-3 w-3" />}
                            Regenerate
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            loading={isBusy}
                            className="border-red-500/35 text-red-600 hover:bg-red-500/10 dark:text-red-400"
                            onClick={() => onAction(c.id, "reject")}
                          >
                            {!isBusy && <X className="h-3.5 w-3.5" />}
                            Reject
                          </Button>
                        </>
                      )}
                    </div>
                  )}

                  {confirmation && (
                    <div className="rounded-md border border-border bg-surface p-3.5 space-y-2.5">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-muted">
                        Confirm YouTube Publish
                      </p>
                      <p className="text-[13px]">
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
                      <p className="text-[13px]">
                        <strong>Posting as:</strong>{" "}
                        {confirmation.posting_channel_name} ({confirmation.posting_channel_id})
                      </p>
                      <p className="whitespace-pre-wrap text-[13px]">
                        <strong>Exact text:</strong> {confirmation.text}
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <Label htmlFor={`publish-delay-${c.id}`} className="text-muted">
                          Delay (30–300s):
                        </Label>
                        <Input
                          id={`publish-delay-${c.id}`}
                          type="text"
                          inputMode="numeric"
                          value={delaySeconds}
                          onChange={(e) => onDelayChange(e.target.value)}
                          className="w-24"
                        />
                        <Button
                          size="sm"
                          loading={isBusy}
                          disabled={
                            !/^\d+$/.test(delaySeconds) ||
                            !Number.isSafeInteger(Number(delaySeconds)) ||
                            Number(delaySeconds) < 30 ||
                            Number(delaySeconds) > 300
                          }
                          onClick={() => onConfirmPublish(c.id)}
                        >
                          {isBusy ? "Scheduling..." : "Confirm & Schedule"}
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={onCancelPreview}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  )}

                  {isRecovering && (
                    <div className="rounded-md border border-red-500/40 bg-surface p-3.5 space-y-2.5">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-red-600 dark:text-red-400">
                        Manual Recovery for Uncertain Send
                      </p>
                      <p className="text-xs text-muted">
                        Check {c.posting_identity || c.posting_channel_id || "the original posting channel"} on this video before resolving.
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <Input
                          aria-label="YouTube Comment ID"
                          placeholder="YouTube Comment ID (if verified on YouTube)"
                          value={recoveryYtId}
                          onChange={(e) => onRecoveryYtIdChange(e.target.value)}
                          className="max-w-xs"
                        />
                        <Button
                          size="sm"
                          loading={isBusy}
                          disabled={!recoveryYtId.trim()}
                          onClick={() => onRecover(c.id, "verified_posted")}
                        >
                          Record Verified Post
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => onRecover(c.id, "confirmed_not_sent")}
                        >
                          Confirmed Not Sent
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => onRecover(c.id, "inconclusive")}
                        >
                          Keep Blocked (Inconclusive)
                        </Button>
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              onAddCustomComment();
            }}
            className="flex items-center gap-2 pt-0.5"
          >
            <Input
              id={`custom-comment-${group.video_id}`}
              aria-label={`Write a custom comment for ${group.title || group.youtube_video_id}`}
              placeholder="+ Write a custom comment for this video..."
              value={customText}
              onChange={(e) => onCustomTextChange(e.target.value)}
            />
            <Button
              type="submit"
              variant="outline"
              size="icon"
              aria-label="Add custom comment"
              title="Add custom comment"
              disabled={!customText.trim()}
            >
              <Send className="h-3.5 w-3.5" />
            </Button>
          </form>
        </div>
    </div>
  );
}
