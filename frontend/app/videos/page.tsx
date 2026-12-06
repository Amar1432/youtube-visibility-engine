"use client";

import { useEffect, useState } from "react";
import { ExternalLink } from "lucide-react";
import { apiFetch, VideoItem } from "@/lib/api";
import { Badge, Card } from "@/components/ui";
import { formatKolkataDateTime } from "@/lib/utils";

function stateTone(state: string) {
  if (state === "ready" || state === "eligible") return "success" as const;
  if (["pending", "processing", "generating", "generation_limited"].includes(state)) {
    return "warning" as const;
  }
  if (state === "failed" || state === "unavailable") return "danger" as const;
  return "neutral" as const;
}

export default function VideosPage() {
  const [videos, setVideos] = useState<VideoItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    apiFetch<VideoItem[]>("/api/videos")
      .then(setVideos)
      .catch((err) => setError(err.message || "Failed to load videos"))
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Videos</h1>
        <p className="text-[13px] text-muted">
          Newest detections first, with metadata and processing status.
        </p>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <p className="text-[13px] text-muted">Loading videos...</p>
      ) : videos.length === 0 ? (
        <Card className="p-5 text-[13px] text-muted">
          No detected videos yet.
        </Card>
      ) : (
        <div className="space-y-2.5">
          {videos.map((v) => (
            <Card key={v.id} className="p-4">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-semibold">
                      {v.title || `(Pending metadata: ${v.youtube_video_id})`}
                    </h2>
                    <Badge tone={stateTone(v.processing_state)}>
                      {v.processing_state === "generation_limited"
                        ? "Daily limit reached"
                        : v.next_retry_at
                          ? "Retry queued"
                          : v.processing_state}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted">
                    Channel: {v.channel_name} · Published:{" "}
                    {formatKolkataDateTime(v.published_at)} · Views:{" "}
                    {v.view_count !== null
                      ? v.view_count.toLocaleString()
                      : "Unavailable"}
                  </p>
                  {v.next_retry_at && (
                    <p className="text-xs text-muted">
                      {v.processing_state === "generation_limited" ? "Resumes after" : "Retries after"}{" "}
                      {formatKolkataDateTime(v.next_retry_at)}.
                    </p>
                  )}
                  {v.status_reason && v.processing_state !== "generation_limited" && (
                    <p className="text-xs text-amber-700 dark:text-amber-300">
                      Reason: {v.status_reason}
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <a
                    href={v.video_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-xs font-medium underline underline-offset-4"
                  >
                    Watch on YouTube
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
