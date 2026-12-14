"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { ExternalLink, MessageSquareReply, Send } from "lucide-react";
import { apiFetch, CommentReplyItem } from "@/lib/api";
import { Badge, Button, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast-provider";
import { cn, formatKolkataDateTime } from "@/lib/utils";

interface CommentReplyThreadProps {
  commentId: number;
  youtubeVideoId: string;
  youtubeCommentId: string | null;
  commentState: string;
  replies?: CommentReplyItem[];
  postingChannelId?: string | null;
  postingChannelName?: string | null;
  canReply: boolean;
  onReplyPosted: (reply: CommentReplyItem) => void;
  className?: string;
}

export function CommentReplyThread({
  commentId,
  youtubeVideoId,
  youtubeCommentId,
  commentState,
  replies = [],
  postingChannelId,
  postingChannelName,
  canReply,
  onReplyPosted,
  className,
}: CommentReplyThreadProps) {
  const [composerOpen, setComposerOpen] = useState(false);
  const [replyText, setReplyText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const composerRef = useRef<HTMLDivElement | null>(null);
  const toast = useToast();

  const canThreadReceiveReplies = commentState === "posted" && Boolean(youtubeCommentId);
  const hasReplies = replies.length > 0;

  if (!hasReplies && !canThreadReceiveReplies) {
    return null;
  }

  function openComposer(targetReply?: CommentReplyItem) {
    setError(null);
    if (
      targetReply &&
      targetReply.author_channel_id !== postingChannelId &&
      targetReply.author_display_name
    ) {
      const mention = `@${targetReply.author_display_name} `;
      setReplyText((current) => {
        const trimmed = current.trimStart();
        if (!trimmed) return mention;
        return trimmed.startsWith(`@${targetReply.author_display_name}`) ? current : `${mention}${trimmed}`;
      });
    }
    setComposerOpen(true);
    window.setTimeout(() => {
      const el = composerRef.current?.querySelector("textarea");
      if (el) {
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      }
    }, 0);
  }

  async function handleSubmit() {
    const clean = replyText.trim();
    if (!clean || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const created = await toast.track(
        apiFetch<CommentReplyItem>(`/api/comments/${commentId}/replies`, {
          method: "POST",
          body: JSON.stringify({ text: clean }),
        }),
        {
          pending: "Publishing reply...",
          success: "Reply posted to YouTube.",
          error: (err) => (err instanceof Error ? err.message : "Failed to publish reply"),
        },
      );
      setReplyText("");
      setComposerOpen(false);
      onReplyPosted(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to publish reply");
    } finally {
      setSubmitting(false);
    }
  }

  if (!hasReplies && !composerOpen) {
    return (
      <div className="flex items-center justify-end">
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => openComposer()}
        >
          <MessageSquareReply className="h-3.5 w-3.5" />
          Reply to thread
        </Button>
      </div>
    );
  }

  return (
    <div
      className={cn(
        "space-y-2.5 rounded-lg border border-border bg-surface-muted/40 p-3",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="inline-flex items-center gap-1.5 text-xs font-medium text-muted">
          <MessageSquareReply className="h-3.5 w-3.5" />
          {hasReplies ? `Replies (${replies.length})` : "Reply to YouTube thread"}
        </p>
        {canThreadReceiveReplies && !composerOpen && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 px-2.5 text-xs"
            onClick={() => openComposer()}
          >
            <MessageSquareReply className="h-3 w-3" />
            Reply
          </Button>
        )}
      </div>

      {hasReplies && (
        <div className="space-y-2">
          {replies.map((reply) => {
            const isOwnReply = Boolean(
              postingChannelId &&
                reply.author_channel_id &&
                reply.author_channel_id === postingChannelId,
            );
            return (
              <div
                key={reply.id}
                className="space-y-0.5 border-l-2 border-emerald-500/50 pl-3 text-xs"
              >
                <div className="flex flex-wrap items-center gap-2 text-muted">
                  <span className="font-medium text-foreground">
                    {reply.author_display_name}
                  </span>
                  {isOwnReply && <Badge tone="success">You</Badge>}
                  {reply.published_at && (
                    <span>{formatKolkataDateTime(reply.published_at)}</span>
                  )}
                  <a
                    href={`https://www.youtube.com/watch?v=${youtubeVideoId}&lc=${reply.youtube_reply_id}`}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 underline underline-offset-2 hover:text-foreground"
                  >
                    View on YouTube
                    <ExternalLink className="h-2.5 w-2.5" />
                  </a>
                  {canThreadReceiveReplies && (
                    <button
                      type="button"
                      onClick={() => openComposer(reply)}
                      className="text-foreground/80 underline underline-offset-2 hover:text-foreground"
                    >
                      Reply
                    </button>
                  )}
                </div>
                <p className="text-[13px] whitespace-pre-wrap text-foreground">
                  {reply.text}
                </p>
              </div>
            );
          })}
        </div>
      )}

      {composerOpen && canThreadReceiveReplies && (
        <div
          ref={composerRef}
          className="space-y-2 rounded-md border border-border bg-surface p-2.5"
        >
          {!canReply ? (
            <p className="text-xs text-muted">
              Connect Google and enable YouTube publishing in{" "}
              <Link
                href="/settings"
                className="font-medium text-foreground underline underline-offset-2"
              >
                Settings
              </Link>{" "}
              before posting replies.
            </p>
          ) : (
            postingChannelName && (
              <p className="text-[11px] text-muted">
                Replying as{" "}
                <span className="font-medium text-foreground">{postingChannelName}</span>
              </p>
            )
          )}

          <Textarea
            rows={2}
            maxLength={2000}
            aria-label="Reply text"
            placeholder="Write your reply to this YouTube comment thread..."
            value={replyText}
            onChange={(e) => setReplyText(e.target.value)}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && canReply) {
                e.preventDefault();
                void handleSubmit();
              }
            }}
            disabled={submitting}
          />

          {error && (
            <p role="alert" className="text-xs text-red-600 dark:text-red-400">
              {error}
            </p>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono text-[11px] text-muted tabular-nums">
              {replyText.trim().length}/2000
            </span>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={submitting}
                onClick={() => {
                  setComposerOpen(false);
                  setError(null);
                }}
              >
                Cancel
              </Button>
              <Button
                type="button"
                size="sm"
                loading={submitting}
                disabled={!canReply || !replyText.trim()}
                onClick={() => void handleSubmit()}
              >
                {!submitting && <Send className="h-3.5 w-3.5" />}
                {submitting ? "Sending..." : "Send reply"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
