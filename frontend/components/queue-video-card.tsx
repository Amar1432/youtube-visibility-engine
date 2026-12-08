"use client";

import Image from "next/image";
import { useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Pencil,
  Play,
  RefreshCw,
  Send,
  X,
} from "lucide-react";
import { CommentGroup } from "@/lib/api";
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
  collapsed: boolean;
  onToggleCollapse: () => void;
  canPublish: boolean;
  busyId: number | null;
  editingId: number | null;
  editText: string;
  preview: (PublishPreview & { commentId: number }) | null;
  delaySeconds: number;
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
  onDelayChange: (value: number) => void;
  onConfirmPublish: (commentId: number) => void;
  onCancelPreview: () => void;
  onStartRecover: (commentId: number) => void;
  onRecoveryYtIdChange: (value: string) => void;
  onRecover: (
    commentId: number,
    outcome: "verified_posted" | "confirmed_not_sent" | "inconclusive",
  ) => void;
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
    return "border-emerald-500/25 border-l-emerald-500 bg-emerald-500/[0.04]";
  }
  if (state === "pending_review" || state === "scheduled" || state === "publishing") {
    return "border-amber-500/25 border-l-amber-500 bg-amber-500/[0.04]";
  }
  if (state === "failed" || state === "uncertain") {
    return "border-red-500/30 border-l-red-500 bg-red-500/[0.04]";
  }
  return "border-border border-l-border bg-surface-muted/30";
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
  collapsed,
  onToggleCollapse,
  canPublish,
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
}: QueueVideoCardProps) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const summary = summarizeStates(group);
  const tags = [
    group.context_json?.content_style,
    ...(group.context_json?.key_points?.slice(0, 2) ?? []),
  ].filter((t): t is string => Boolean(t && t.trim()));

  return (
    <div className="p-4 space-y-3.5">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <a
            href={group.video_url}
            target="_blank"
            rel="noreferrer"
            aria-label={`Watch ${group.title || group.youtube_video_id} on YouTube`}
            className="group relative aspect-video w-28 shrink-0 overflow-hidden rounded-md border border-border bg-surface-muted sm:w-32"
          >
            {!thumbFailed ? (
              <Image
                src={`https://i.ytimg.com/vi/${group.youtube_video_id}/mqdefault.jpg`}
                alt={group.title || group.youtube_video_id}
                width={128}
                height={72}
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
            <h3 className="text-sm font-semibold leading-snug sm:text-[15px]">
              {group.title || group.youtube_video_id}
            </h3>
            <p className="text-xs text-muted">
              Published {formatKolkataDateTime(group.published_at)} ·{" "}
              {group.view_count !== null
                ? `${group.view_count.toLocaleString()} views`
                : "Views unavailable"}
              {group.context_json?.topic ? ` · Topic: ${group.context_json.topic}` : ""}
            </p>
            {tags.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {tags.map((tag) => (
                  <Badge key={tag} tone="neutral">
                    {tag}
                  </Badge>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {summary.pending > 0 && <Badge tone="warning">{summary.pending} pending</Badge>}
          {summary.approved > 0 && <Badge tone="success">{summary.approved} approved</Badge>}
          {summary.scheduled > 0 && <Badge tone="warning">{summary.scheduled} scheduled</Badge>}
          {summary.attention > 0 && <Badge tone="danger">{summary.attention} attention</Badge>}
          {summary.posted > 0 && <Badge tone="success">{summary.posted} posted</Badge>}
          <a
            href={group.video_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-surface px-2.5 text-xs font-medium text-foreground shadow-xs transition-colors hover:bg-surface-muted"
          >
            Open video
            <ExternalLink className="h-3 w-3" />
          </a>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onToggleCollapse}
            aria-expanded={!collapsed}
          >
            {collapsed ? (
              <>
                <span>Expand video</span>
                <ChevronDown className="h-3.5 w-3.5" />
              </>
            ) : (
              <>
                <span>Hide</span>
                <ChevronUp className="h-3.5 w-3.5" />
              </>
            )}
          </Button>
        </div>
      </div>

      {!collapsed && (
        <div className="space-y-3 pt-1">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-muted">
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
                <div
                  key={c.id}
                  className={cn(
                    "space-y-2.5 rounded-lg border border-l-[3px] p-3.5",
                    commentCardAccent(c.state),
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge className="capitalize">{c.tone}</Badge>
                      <Badge tone={commentTone(c.state)}>{formatStateLabel(c.state)}</Badge>
                      <span className="inline-flex items-center gap-1.5 text-xs font-medium tabular-nums">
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
                          disabled={isBusy}
                          onClick={() => onSaveEdit(c.id)}
                        >
                          Save edit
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

                  {c.replies && c.replies.length > 0 && (
                    <div className="space-y-2 rounded-md border border-border bg-surface p-3">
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
                              <span>{formatKolkataDateTime(reply.published_at)}</span>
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
                          <p className="text-[13px] text-foreground">{reply.text}</p>
                        </div>
                      ))}
                    </div>
                  )}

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
                          variant="secondary"
                          disabled={isBusy}
                          onClick={() => onAction(c.id, "approve")}
                        >
                          <Check className="h-3.5 w-3.5" />
                          Approve
                        </Button>
                      )}
                      {c.state === "approved" && (
                        <Button
                          size="sm"
                          disabled={isBusy || !canPublish}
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
                          <Play className="h-3 w-3 fill-current" />
                          Publish
                        </Button>
                      )}
                      {c.state === "scheduled" && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => onAction(c.id, "cancel")}
                        >
                          Cancel scheduled
                        </Button>
                      )}
                      {c.state === "uncertain" && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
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
                            disabled={isBusy}
                            onClick={() => onAction(c.id, "regenerate")}
                          >
                            <RefreshCw className="h-3 w-3" />
                            Regenerate
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={isBusy}
                            className="border-red-500/35 text-red-600 hover:bg-red-500/10 dark:text-red-400"
                            onClick={() => onAction(c.id, "reject")}
                          >
                            <X className="h-3.5 w-3.5" />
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
                          type="number"
                          min={30}
                          max={300}
                          value={delaySeconds}
                          onChange={(e) => onDelayChange(Number(e.target.value))}
                          className="w-24"
                        />
                        <Button
                          size="sm"
                          disabled={
                            isBusy ||
                            !Number.isInteger(delaySeconds) ||
                            delaySeconds < 30 ||
                            delaySeconds > 300
                          }
                          onClick={() => onConfirmPublish(c.id)}
                        >
                          Confirm & Schedule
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
                          disabled={isBusy || !recoveryYtId.trim()}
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
                </div>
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
              aria-label="Custom comment"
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
      )}
    </div>
  );
}
