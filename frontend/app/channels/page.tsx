"use client";

import React, { useEffect, useMemo, useState } from "react";
import { Check, Copy, Link2, Play, Plus, Search } from "lucide-react";
import { apiFetch, Channel, PublishingSettings } from "@/lib/api";
import { Badge, Button, Card, Input, Select } from "@/components/ui";
import { cn, formatKolkataDateTime } from "@/lib/utils";

function subTone(status: string | undefined) {
  if (status === "active") return "success" as const;
  if (status === "pending" || status === "unsubscribing") return "warning" as const;
  if (status === "failed" || status === "expired") return "danger" as const;
  return "neutral" as const;
}

function rowAccent(status: string | undefined): string {
  if (status === "active") return "border-l-emerald-500";
  if (status === "pending" || status === "unsubscribing") return "border-l-amber-500";
  if (status === "failed" || status === "expired") return "border-l-red-500";
  return "border-l-transparent";
}

function formatStatusLabel(status: string | undefined): string {
  if (!status) return "Unknown";
  return status.charAt(0).toUpperCase() + status.slice(1);
}

export default function ChannelsPage() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [channelId, setChannelId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [category, setCategory] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [filterBy, setFilterBy] = useState("all");
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editCategory, setEditCategory] = useState("");

  async function loadChannels() {
    setLoading(true);
    try {
      const [list, settingsResp] = await Promise.all([
        apiFetch<Channel[]>("/api/channels"),
        apiFetch<PublishingSettings>("/api/settings").catch(() => null),
      ]);
      setChannels(list);
      if (settingsResp) setSettings(settingsResp);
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

  async function handleCopyId(ytId: string) {
    try {
      await navigator.clipboard.writeText(ytId);
      setCopiedId(ytId);
      setTimeout(() => {
        setCopiedId((current) => (current === ytId ? null : current));
      }, 1200);
    } catch {
      // ignore clipboard unavailability
    }
  }

  const activeWebSubCount = useMemo(
    () => channels.filter((c) => c.subscription?.status === "active").length,
    [channels],
  );

  const followLimit = settings?.follow_limit ?? 20;
  const followUsed = settings?.active_follows_count ?? channels.length;
  const followPct = followLimit > 0 ? Math.min(100, Math.round((followUsed / followLimit) * 100)) : 0;

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const c of channels) {
      if (c.category?.trim()) set.add(c.category.trim());
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [channels]);

  const visibleChannels = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return channels.filter((ch) => {
      if (q) {
        const hay = `${ch.display_name} ${ch.resolved_name} ${ch.category} ${ch.youtube_channel_id}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (filterBy === "active") return ch.subscription?.status === "active";
      if (filterBy === "retry") {
        return Boolean(ch.metadata_retry_at) || ch.subscription?.status !== "active";
      }
      if (filterBy.startsWith("cat:")) {
        return ch.category.trim().toLowerCase() === filterBy.slice(4).toLowerCase();
      }
      return true;
    });
  }, [channels, searchQuery, filterBy]);

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <header className="flex flex-col gap-3 pb-1 md:flex-row md:items-start md:justify-between">
        <div className="space-y-1">
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Channels</h1>
          <p className="text-[13px] text-muted">
            Monitor public YouTube channels via WebSub push notifications.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <Badge tone={activeWebSubCount > 0 ? "success" : "neutral"} className="gap-1.5 rounded-full px-2.5">
            <span
              aria-hidden="true"
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                activeWebSubCount > 0 ? "bg-emerald-500" : "bg-muted",
              )}
            />
            {activeWebSubCount} Active WebSub
          </Badge>

          <div className="inline-flex items-center gap-2 rounded-full border border-border bg-surface-muted px-2.5 py-0.5 text-[11px] font-medium text-muted">
            <span className="tabular-nums whitespace-nowrap">
              {followUsed} / {followLimit} channels followed
            </span>
            <div
              className="h-1.5 w-10 overflow-hidden rounded-full bg-background"
              role="progressbar"
              aria-valuenow={followPct}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Channel follow limit usage"
            >
              <div
                className={cn(
                  "h-full rounded-full transition-all",
                  followPct >= 90 ? "bg-amber-500" : "bg-emerald-500",
                )}
                style={{ width: `${Math.max(followUsed > 0 ? 4 : 0, followPct)}%` }}
              />
            </div>
          </div>
        </div>
      </header>

      <Card className="space-y-3 p-4">
        <div className="space-y-0.5">
          <h2 className="text-[15px] font-semibold tracking-tight">Add channel</h2>
          <p className="text-xs text-muted">
            Paste a UC channel ID, @handle, or YouTube channel URL.
          </p>
        </div>
        <form onSubmit={handleAdd} className="flex flex-col gap-2 lg:flex-row lg:items-center">
          <div className="relative min-w-0 lg:flex-1">
            <Link2
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
            />
            <Input
              aria-label="Channel ID, handle, or URL"
              placeholder="Channel ID (UC...), @handle, or URL"
              value={channelId}
              onChange={(e) => setChannelId(e.target.value)}
              className="pl-8"
              required
            />
          </div>
          <Input
            aria-label="Display name"
            placeholder="Display name (optional)"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            className="lg:w-48"
          />
          <Input
            aria-label="Category"
            placeholder="Category (e.g. Nutrition)"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="lg:w-48"
          />
          <Button type="submit" disabled={submitting} className="shrink-0">
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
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
        <Card className="p-5 text-[13px] text-muted">Loading channels...</Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-border p-4 sm:flex-row sm:items-center sm:justify-between">
            <h2 className="text-[15px] font-semibold tracking-tight shrink-0">
              Monitored Channels ({visibleChannels.length})
            </h2>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative w-full sm:w-64">
                <Search
                  aria-hidden="true"
                  className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
                />
                <Input
                  id="search-channels-input"
                  aria-label="Search channels or categories"
                  type="search"
                  placeholder="Search channels or categories..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="pl-8"
                />
              </div>

              <Select
                id="status-filter-select"
                aria-label="Filter by category or status"
                value={filterBy}
                onChange={(e) => setFilterBy(e.target.value)}
                className="sm:w-44"
              >
                <option value="all">All statuses</option>
                <option value="active">Active</option>
                <option value="retry">Retry due</option>
                {categories.map((cat) => (
                  <option key={cat} value={`cat:${cat}`}>
                    Category: {cat}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          {visibleChannels.length === 0 ? (
            <div className="p-5 text-[13px] text-muted">
              {channels.length === 0
                ? "No monitored channels yet."
                : "No channels match the current search or filter."}
            </div>
          ) : (
            <div className="divide-y divide-border">
              {visibleChannels.map((ch) => {
                const isEditing = editingId === ch.id;
                const status = ch.subscription?.status;
                return (
                  <article
                    key={ch.id}
                    className={cn(
                      "border-l-[3px] p-4 transition-colors hover:bg-surface-muted/30",
                      rowAccent(status),
                    )}
                  >
                    <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                      <div className="flex items-start gap-3 min-w-0">
                        <div
                          className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-red-500/30 bg-red-500/10 text-red-500"
                          aria-hidden="true"
                        >
                          <Play className="h-4 w-4 fill-current" />
                        </div>

                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <h3 className="text-sm font-semibold text-foreground">
                              {ch.display_name}
                            </h3>
                            {ch.category && (
                              <Badge className="rounded-full px-2">{ch.category}</Badge>
                            )}
                            <Badge tone={subTone(status)} className="gap-1.5 rounded-full px-2">
                              <span
                                aria-hidden="true"
                                className={cn(
                                  "h-1.5 w-1.5 rounded-full",
                                  status === "active"
                                    ? "bg-emerald-500"
                                    : status === "failed" || status === "expired"
                                      ? "bg-red-500"
                                      : "bg-amber-500",
                                )}
                              />
                              {formatStatusLabel(status)}
                            </Badge>
                          </div>

                          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
                            <span>Resolved: {ch.resolved_name}</span>
                            <span aria-hidden="true">·</span>
                            <span className="inline-flex items-center gap-1 font-mono">
                              ID: {ch.youtube_channel_id}
                              <button
                                type="button"
                                onClick={() => handleCopyId(ch.youtube_channel_id)}
                                aria-label={`Copy channel ID ${ch.youtube_channel_id}`}
                                title="Copy channel ID"
                                className="inline-flex h-5 w-5 items-center justify-center rounded text-muted transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
                              >
                                {copiedId === ch.youtube_channel_id ? (
                                  <Check className="h-3 w-3 text-emerald-500" aria-hidden="true" />
                                ) : (
                                  <Copy className="h-3 w-3" aria-hidden="true" />
                                )}
                              </button>
                            </span>
                          </div>

                          <p className="font-mono text-xs text-muted tabular-nums">
                            Next renewal: {formatKolkataDateTime(ch.subscription?.next_renewal_at)}{" "}
                            · Lease expires:{" "}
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
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-1.5 pl-12 lg:justify-end lg:pl-0">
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
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => handleRemove(ch.id)}
                          className="border-red-500/40 bg-red-500/10 text-red-700 hover:bg-red-500/20 dark:text-red-300"
                        >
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
                          <Button size="sm" onClick={() => handleSaveEdit(ch.id)}>
                            Save
                          </Button>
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
                  </article>
                );
              })}
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
