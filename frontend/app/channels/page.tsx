"use client";

import React, { useEffect, useState } from "react";
import { apiFetch, Channel } from "@/lib/api";
import { Badge, Button, Card, Input } from "@/components/ui";
import { formatKolkataDateTime } from "@/lib/utils";

function subTone(status: string | undefined) {
  if (status === "active") return "success" as const;
  if (status === "pending" || status === "unsubscribing") return "warning" as const;
  if (status === "failed" || status === "expired") return "danger" as const;
  return "neutral" as const;
}

export default function ChannelsPage() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [channelId, setChannelId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [category, setCategory] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editCategory, setEditCategory] = useState("");

  async function loadChannels() {
    setLoading(true);
    try {
      const list = await apiFetch<Channel[]>("/api/channels");
      setChannels(list);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load channels");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadChannels();
  }, []);

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const created = await apiFetch<Channel>("/api/channels", {
        method: "POST",
        body: JSON.stringify({
          youtube_channel_id: channelId,
          display_name: displayName || undefined,
          category,
        }),
      });
      setChannels((prev) => [created, ...prev]);
      setChannelId("");
      setDisplayName("");
      setCategory("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add channel");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSaveEdit(id: number) {
    setError(null);
    try {
      const updated = await apiFetch<Channel>(`/api/channels/${id}`, {
        method: "PUT",
        body: JSON.stringify({
          display_name: editName,
          category: editCategory,
        }),
      });
      setChannels((prev) => prev.map((c) => (c.id === id ? updated : c)));
      setEditingId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update channel");
    }
  }

  async function handleRemove(id: number) {
    setError(null);
    try {
      await apiFetch(`/api/channels/${id}`, { method: "DELETE" });
      setChannels((prev) => prev.filter((c) => c.id !== id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove channel");
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Channels</h1>
        <p className="text-[13px] text-muted">
          Monitor public YouTube channels via WebSub push notifications.
        </p>
      </div>

      <Card className="p-4">
        <h2 className="text-[13px] font-semibold">Add channel</h2>
        <form onSubmit={handleAdd} className="mt-2.5 grid gap-2.5 md:grid-cols-4">
          <Input
            aria-label="Channel ID, handle, or URL"
            placeholder="Channel ID (UC...), @handle, or URL"
            value={channelId}
            onChange={(e) => setChannelId(e.target.value)}
            required
          />
          <Input
            aria-label="Display name"
            placeholder="Display name (optional)"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
          <Input
            aria-label="Category"
            placeholder="Category (e.g. Nutrition)"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          />
          <Button type="submit" disabled={submitting}>
            {submitting ? "Adding..." : "Add channel"}
          </Button>
        </form>
      </Card>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {loading ? (
        <p className="text-[13px] text-muted">Loading channels...</p>
      ) : channels.length === 0 ? (
        <Card className="p-5 text-[13px] text-muted">
          No monitored channels yet.
        </Card>
      ) : (
        <div className="space-y-2.5">
          {channels.map((ch) => {
            const isEditing = editingId === ch.id;
            return (
              <Card key={ch.id} className="p-4">
                <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold">{ch.display_name}</h3>
                      {ch.category && <Badge>{ch.category}</Badge>}
                      <Badge tone={subTone(ch.subscription?.status)}>
                        {ch.subscription?.status ?? "unknown"}
                      </Badge>
                    </div>
                    <p className="text-xs text-muted">
                      Resolved: {ch.resolved_name} · ID:{" "}
                      <span className="font-mono">{ch.youtube_channel_id}</span>
                    </p>
                    <p className="text-xs text-muted">
                      Next renewal:{" "}
                      {formatKolkataDateTime(ch.subscription?.next_renewal_at)} ·
                      Lease expires:{" "}
                      {formatKolkataDateTime(ch.subscription?.lease_expires_at)}
                    </p>
                    {ch.metadata_retry_at && (
                      <p className="text-xs text-muted">
                        Upload details retry after {formatKolkataDateTime(ch.metadata_retry_at)}.
                      </p>
                    )}
                    {ch.subscription?.last_error && (
                      <p className="text-xs text-red-600 dark:text-red-400">
                        {ch.subscription.last_error}
                      </p>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        setEditingId(ch.id);
                        setEditName(ch.display_name);
                        setEditCategory(ch.category);
                      }}
                    >
                      Edit
                    </Button>
                    <Button variant="danger" size="sm" onClick={() => handleRemove(ch.id)}>
                      Remove
                    </Button>
                  </div>
                </div>

                {isEditing && (
                  <div className="mt-3 grid gap-2.5 border-t border-border pt-3 md:grid-cols-3">
                    <Input
                      aria-label="Edit display name"
                      value={editName}
                      onChange={(e) => setEditName(e.target.value)}
                      placeholder="Display name"
                    />
                    <Input
                      aria-label="Edit category"
                      value={editCategory}
                      onChange={(e) => setEditCategory(e.target.value)}
                      placeholder="Category"
                    />
                    <div className="flex gap-1.5">
                      <Button size="sm" onClick={() => handleSaveEdit(ch.id)}>Save</Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setEditingId(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
