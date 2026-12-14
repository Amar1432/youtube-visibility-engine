"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import {
  Check,
  Copy,
  Download,
  FileSpreadsheet,
  Link2,
  Play,
  Plus,
  Search,
  Upload,
  X,
} from "lucide-react";
import {
  apiFetch,
  BulkChannelUploadResponse,
  Channel,
  CustomToneItem,
  fetchSampleChannelsCsv,
  PromptReviewResponse,
  PublishingSettings,
} from "@/lib/api";
import {
  normalizeToneLabel,
  PromptToneEditor,
  validateCustomTonesList,
} from "@/components/prompt-tone-editor";
import { useToast } from "@/components/toast-provider";
import { Badge, Button, Card, Input, Label, Select } from "@/components/ui";
import { cn, formatKolkataDateTime } from "@/lib/utils";

const DEFAULT_FALLBACK_TONES: CustomToneItem[] = [
  { name: "funny", description: "light joke specific to the topic" },
  { name: "curious", description: "one concrete follow-up question" },
  { name: "insightful", description: "thoughtful implication from the source material" },
  { name: "contrarian", description: "respectful tradeoff or alternative explanation" },
  { name: "discussion", description: "invite others to share a relevant experience or perspective" },
];

interface PromptTestResult {
  video_title: string;
  comments: { tone: string; text: string; score: number }[];
  issues: string[];
}

function MarkdownPreview({ text }: { text: string }) {
  return (
    <div className="space-y-2 break-words text-sm leading-relaxed [&_h1]:text-lg [&_h1]:font-semibold [&_h2]:font-semibold [&_li]:ml-5 [&_li]:list-disc [&_pre]:overflow-auto [&_pre]:rounded [&_pre]:bg-surface-muted [&_pre]:p-2">
      <ReactMarkdown skipHtml components={{ a: ({ children }) => <span>{children}</span>, img: () => null }}>
        {text}
      </ReactMarkdown>
    </div>
  );
}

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

interface TriStateOverrideControlProps {
  label: string;
  description: string;
  value: boolean | null;
  globalEnabled: boolean;
  onChange: (next: boolean | null) => void;
}

function TriStateOverrideControl({
  label,
  description,
  value,
  globalEnabled,
  onChange,
}: TriStateOverrideControlProps) {
  const options: { key: "global" | "on" | "off"; title: string; next: boolean | null }[] = [
    { key: "global", title: `Global (${globalEnabled ? "On" : "Off"})`, next: null },
    { key: "on", title: "On", next: true },
    { key: "off", title: "Off", next: false },
  ];

  return (
    <div className="space-y-2 rounded-md border border-border bg-surface p-2.5">
      <div className="space-y-0.5">
        <p className="text-xs font-medium text-foreground">{label}</p>
        <p className="text-[11px] leading-snug text-muted">{description}</p>
      </div>
      <div
        role="group"
        aria-label={label}
        className="grid grid-cols-3 gap-1 rounded-md border border-border bg-surface-muted p-0.5"
      >
        {options.map((opt) => {
          const active = value === opt.next;
          return (
            <button
              key={opt.key}
              type="button"
              aria-pressed={active}
              onClick={() => onChange(opt.next)}
              className={cn(
                "cursor-pointer rounded px-1.5 py-1 text-[11px] font-medium transition-colors",
                active
                  ? opt.next === true
                    ? "bg-emerald-600 text-white shadow-xs"
                    : opt.next === false
                      ? "bg-amber-600 text-white shadow-xs"
                      : "bg-surface text-foreground shadow-xs"
                  : "text-muted hover:text-foreground",
              )}
            >
              {opt.title}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export default function ChannelsPage() {
  const toast = useToast();
  const [channels, setChannels] = useState<Channel[]>([]);
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [channelId, setChannelId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [category, setCategory] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const [addMode, setAddMode] = useState<"single" | "bulk">("single");
  const [csvFileName, setCsvFileName] = useState<string | null>(null);
  const [csvText, setCsvText] = useState<string>("");
  const [uploadingCsv, setUploadingCsv] = useState(false);
  const [downloadingSample, setDownloadingSample] = useState(false);
  const [bulkResult, setBulkResult] = useState<BulkChannelUploadResponse | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [filterBy, setFilterBy] = useState("all");
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editCategory, setEditCategory] = useState("");
  const [editCustomPrompt, setEditCustomPrompt] = useState("");
  const [inheritPrompt, setInheritPrompt] = useState(true);
  const [editCustomTones, setEditCustomTones] = useState<CustomToneItem[] | null>(null);
  const [promptReview, setPromptReview] = useState<PromptReviewResponse | null>(null);
  const [editSaveError, setEditSaveError] = useState<string | null>(null);
  const editErrorRef = useRef<HTMLDivElement | null>(null);
  const [videoLink, setVideoLink] = useState("");
  const [promptTest, setPromptTest] = useState<PromptTestResult | null>(null);
  const [testingPrompt, setTestingPrompt] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const testRevision = useRef(0);
  const [editAutoReply, setEditAutoReply] = useState<boolean | null>(null);
  const [editShortsComments, setEditShortsComments] = useState<boolean | null>(null);
  const [editAutomation, setEditAutomation] = useState<boolean | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [removingId, setRemovingId] = useState<number | null>(null);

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
    setBulkResult(null);
    try {
      const created = await toast.track(
        apiFetch<Channel>("/api/channels", {
          method: "POST",
          body: JSON.stringify({
            youtube_channel_id: channelId,
            display_name: displayName || undefined,
            category,
          }),
        }),
        {
          pending: "Adding channel...",
          success: (ch) => `Added channel ${ch.display_name}.`,
          error: (err) => (err instanceof Error ? err.message : "Failed to add channel"),
        },
      );
      setChannels((prev) => [created, ...prev]);
      setSettings((prev) =>
        prev
          ? {
              ...prev,
              active_follows_count: (prev.active_follows_count ?? channels.length) + 1,
            }
          : prev,
      );
      setChannelId("");
      setDisplayName("");
      setCategory("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add channel");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDownloadSampleCsv() {
    setDownloadingSample(true);
    setError(null);
    try {
      const csvContent = await toast.track(fetchSampleChannelsCsv(), {
        pending: "Downloading sample CSV...",
        success: "Sample CSV downloaded.",
        error: (err) =>
          err instanceof Error ? err.message : "Failed to download sample CSV",
      });
      const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "channels-sample.csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to download sample CSV");
    } finally {
      setDownloadingSample(false);
    }
  }

  async function handleCsvFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    setError(null);
    setBulkResult(null);
    if (!file) {
      setCsvFileName(null);
      setCsvText("");
      return;
    }
    if (file.size > 262144) {
      setError("CSV file exceeds the 256 KB limit.");
      setCsvFileName(null);
      setCsvText("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    try {
      const content = await file.text();
      setCsvFileName(file.name);
      setCsvText(content);
    } catch {
      setError("Could not read selected CSV file.");
      setCsvFileName(null);
      setCsvText("");
    }
  }

  async function handleBulkUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!csvText.trim()) {
      setError("Choose a non-empty CSV file first.");
      return;
    }
    setUploadingCsv(true);
    setError(null);
    setBulkResult(null);
    try {
      const result = await toast.track(
        apiFetch<BulkChannelUploadResponse>("/api/channels/bulk", {
          method: "POST",
          body: JSON.stringify({ csv_text: csvText }),
        }),
        {
          pending: "Importing channels from CSV...",
          success: (res) =>
            `CSV import complete: ${res.added_count} added, ${res.skipped_count} skipped, ${res.failed_count} failed.`,
          error: (err) => (err instanceof Error ? err.message : "Bulk CSV import failed"),
        },
      );
      setBulkResult(result);
      setCsvFileName(null);
      setCsvText("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      if (result.added_count > 0) {
        await loadChannels();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk CSV import failed");
    } finally {
      setUploadingCsv(false);
    }
  }

  function focusEditError() {
    requestAnimationFrame(() => editErrorRef.current?.focus());
  }

  function buildTonesPayload(tones: CustomToneItem[] | null): CustomToneItem[] | null {
    if (tones === null) return null;
    return tones.map((t) => ({
      name: normalizeToneLabel(t.name),
      description: t.description.trim(),
    }));
  }

  async function handleSaveEdit(id: number) {
    setError(null);
    setEditSaveError(null);

    if (!editName.trim()) {
      setEditSaveError("Display name is required.");
      focusEditError();
      return;
    }
    const tonesError = validateCustomTonesList(editCustomTones);
    if (tonesError) {
      setEditSaveError(tonesError);
      focusEditError();
      return;
    }

    const tonesPayload = buildTonesPayload(editCustomTones);
    const promptToSave = inheritPrompt ? null : editCustomPrompt.trim() || null;

    if (!inheritPrompt && editCustomPrompt.length > 20000) {
      try {
        const rev = await apiFetch<PromptReviewResponse>("/api/channels/review-prompt", {
          method: "POST",
          body: JSON.stringify({
            custom_generation_prompt: editCustomPrompt,
            custom_tones: tonesPayload,
          }),
        });
        setPromptReview(rev);
        setEditSaveError(rev.summary);
      } catch {
        setEditSaveError("Prompt exceeds the 20,000-character limit.");
      }
      focusEditError();
      return;
    }

    setSavingEdit(true);
    try {
      const updated = await toast.track(
        apiFetch<Channel>(`/api/channels/${id}`, {
          method: "PUT",
          body: JSON.stringify({
            display_name: editName.trim(),
            category: editCategory,
            custom_generation_prompt: promptToSave,
            custom_tones: tonesPayload,
            auto_reply_enabled: editAutoReply,
            shorts_comments_enabled: editShortsComments,
            automation_enabled: editAutomation,
          }),
        }),
        {
          pending: "Saving channel settings...",
          success: (ch) => `Saved settings for ${ch.display_name}.`,
          error: (err) => (err instanceof Error ? err.message : "Failed to update channel"),
        },
      );
      setChannels((prev) => prev.map((c) => (c.id === id ? updated : c)));
      setEditingId(null);
      setPromptReview(null);
      setEditSaveError(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update channel";
      setEditSaveError(msg);
      if (promptToSave) {
        apiFetch<PromptReviewResponse>("/api/channels/review-prompt", {
          method: "POST",
          body: JSON.stringify({
            custom_generation_prompt: editCustomPrompt,
            custom_tones: tonesPayload,
          }),
        })
          .then((rev) => setPromptReview(rev))
          .catch(() => {});
      }
      focusEditError();
    } finally {
      setSavingEdit(false);
    }
  }

  function clearPromptTest() {
    testRevision.current += 1;
    setPromptTest(null);
    setTestError(null);
  }

  async function handleTestPrompt(id: number) {
    const tonesError = validateCustomTonesList(editCustomTones);
    if (tonesError) {
      setTestError(tonesError);
      return;
    }
    const revision = ++testRevision.current;
    setTestingPrompt(true);
    setPromptTest(null);
    setTestError(null);
    try {
      const result = await toast.track(
        apiFetch<PromptTestResult>(`/api/channels/${id}/test-prompt`, {
          method: "POST",
          body: JSON.stringify({
            video_url: videoLink,
            custom_generation_prompt: inheritPrompt ? null : editCustomPrompt.trim() || null,
            custom_tones: buildTonesPayload(editCustomTones),
          }),
        }),
        {
          pending: "Generating comment preview...",
          success: (res) =>
            res.comments.length > 0
              ? `Generated ${res.comments.length} preview comment${res.comments.length === 1 ? "" : "s"}.`
              : "Preview finished with issues.",
          error: (err) => (err instanceof Error ? err.message : "Failed to test prompt"),
        },
      );
      if (revision === testRevision.current) setPromptTest(result);
    } catch (err) {
      if (revision === testRevision.current) setTestError(err instanceof Error ? err.message : "Failed to test prompt");
    } finally {
      setTestingPrompt(false);
    }
  }

  async function handleRemove(id: number) {
    setError(null);
    setRemovingId(id);
    try {
      await toast.track(apiFetch(`/api/channels/${id}`, { method: "DELETE" }), {
        pending: "Removing channel...",
        success: "Channel removed.",
        error: (err) => (err instanceof Error ? err.message : "Failed to remove channel"),
      });
      setChannels((prev) => prev.filter((c) => c.id !== id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove channel");
    } finally {
      setRemovingId((current) => (current === id ? null : current));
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
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-0.5">
            <h2 id="add-channel-heading" className="text-[15px] font-semibold tracking-tight">
              {addMode === "single" ? "Add channel" : "Bulk import channels via CSV"}
            </h2>
            <p className="text-xs text-muted">
              {addMode === "single"
                ? "Paste a UC channel ID, @handle, or YouTube channel URL."
                : "Upload a CSV with youtube_channel_id, display_name, and category columns (max 100 rows)."}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleDownloadSampleCsv}
              loading={downloadingSample}
            >
              {!downloadingSample && <Download className="h-3.5 w-3.5" aria-hidden="true" />}
              {downloadingSample ? "Downloading..." : "Download sample CSV"}
            </Button>

            <div
              role="group"
              aria-label="Channel input mode"
              className="inline-flex rounded-md border border-border bg-surface-muted p-0.5"
            >
              <button
                type="button"
                aria-pressed={addMode === "single"}
                onClick={() => {
                  setAddMode("single");
                  setError(null);
                }}
                className={cn(
                  "inline-flex h-6 cursor-pointer items-center rounded px-2.5 text-xs font-medium transition-colors",
                  addMode === "single"
                    ? "bg-surface text-foreground shadow-xs"
                    : "text-muted hover:text-foreground",
                )}
              >
                Single
              </button>
              <button
                type="button"
                aria-pressed={addMode === "bulk"}
                onClick={() => {
                  setAddMode("bulk");
                  setError(null);
                }}
                className={cn(
                  "inline-flex h-6 cursor-pointer items-center gap-1 rounded px-2.5 text-xs font-medium transition-colors",
                  addMode === "bulk"
                    ? "bg-surface text-foreground shadow-xs"
                    : "text-muted hover:text-foreground",
                )}
              >
                <FileSpreadsheet className="h-3 w-3" aria-hidden="true" />
                Bulk CSV
              </button>
            </div>
          </div>
        </div>

        {addMode === "single" ? (
          <form
            aria-labelledby="add-channel-heading"
            onSubmit={handleAdd}
            className="flex flex-col gap-2 lg:flex-row lg:items-center"
          >
            <div className="relative min-w-0 lg:flex-1">
              <Link2
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
              />
              <Input
                name="youtube_channel_id"
                aria-label="Channel ID, handle, or URL"
                placeholder="Channel ID (UC...), @handle, or URL"
                value={channelId}
                onChange={(e) => setChannelId(e.target.value)}
                className="pl-8"
                required
              />
            </div>
            <Input
              name="display_name"
              aria-label="Display name"
              placeholder="Display name (optional)"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="lg:w-48"
            />
            <Input
              name="category"
              aria-label="Category"
              placeholder="Category (e.g. Nutrition)"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="lg:w-48"
            />
            <Button type="submit" loading={submitting} className="shrink-0">
              {!submitting && <Plus className="h-3.5 w-3.5" aria-hidden="true" />}
              {submitting ? "Adding..." : "Add channel"}
            </Button>
          </form>
        ) : (
          <form
            aria-labelledby="add-channel-heading"
            onSubmit={handleBulkUpload}
            className="space-y-3"
          >
            <div className="flex flex-col gap-2.5 rounded-md border border-dashed border-border bg-surface-muted/40 p-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-1">
                <label
                  htmlFor="bulk-csv-file"
                  className="block text-xs font-medium text-foreground"
                >
                  Select CSV file
                </label>
                <input
                  ref={fileInputRef}
                  id="bulk-csv-file"
                  name="csv_file"
                  type="file"
                  accept=".csv,text/csv"
                  aria-describedby="bulk-csv-help"
                  onChange={handleCsvFileChange}
                  className="block w-full text-xs text-muted file:mr-3 file:cursor-pointer file:rounded-md file:border file:border-border file:bg-surface file:px-2.5 file:py-1 file:text-xs file:font-medium file:text-foreground hover:file:bg-surface-muted focus-visible:outline-2 focus-visible:outline-ring"
                />
                <p id="bulk-csv-help" className="text-[11px] text-muted">
                  {csvFileName
                    ? `Selected: ${csvFileName}`
                    : "Accepted headers: youtube_channel_id, display_name, category (UTF-8, up to 256 KB)."}
                </p>
              </div>

              <Button
                type="submit"
                loading={uploadingCsv}
                disabled={!csvText.trim()}
                className="shrink-0"
              >
                {!uploadingCsv && <Upload className="h-3.5 w-3.5" aria-hidden="true" />}
                {uploadingCsv ? "Importing..." : "Upload CSV"}
              </Button>
            </div>
          </form>
        )}

        {bulkResult && (
          <div
            role="status"
            aria-live="polite"
            className="space-y-2 rounded-md border border-border bg-surface-muted/40 p-3 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 font-medium">
                <span>
                  Processed {bulkResult.total_rows} row{bulkResult.total_rows === 1 ? "" : "s"}:
                </span>
                <Badge tone="success">{bulkResult.added_count} added</Badge>
                <Badge tone="neutral">{bulkResult.skipped_count} skipped</Badge>
                {bulkResult.failed_count > 0 && (
                  <Badge tone="danger">{bulkResult.failed_count} failed</Badge>
                )}
              </div>
              <button
                type="button"
                aria-label="Dismiss import summary"
                onClick={() => setBulkResult(null)}
                className="rounded p-0.5 text-muted hover:bg-surface-muted hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            {bulkResult.results.length > 0 && (
              <div className="max-h-44 space-y-1 overflow-y-auto border-t border-border pt-2">
                {bulkResult.results.map((r) => (
                  <div
                    key={`${r.row_number}-${r.input_identifier}`}
                    className="flex flex-wrap items-center justify-between gap-2 text-[11px]"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="font-mono text-muted">Row {r.row_number}</span>
                      <span className="truncate font-mono text-foreground">
                        {r.input_identifier || "(empty)"}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-muted">
                        {r.status === "added" && r.channel
                          ? r.channel.resolved_name
                          : r.reason || ""}
                      </span>
                      <Badge
                        tone={
                          r.status === "added"
                            ? "success"
                            : r.status === "failed"
                              ? "danger"
                              : "neutral"
                        }
                      >
                        {r.status}
                      </Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </Card>

      {!loading && !settings && (
        <p role="alert" className="text-sm text-amber-700">
          Global settings could not be loaded. Refresh the page to edit channel settings.
        </p>
      )}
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
                            {ch.automation_enabled === false && (
                              <Badge tone="warning" className="rounded-full px-2">
                                All events paused
                              </Badge>
                            )}
                            {ch.automation_enabled === true && (
                              <Badge tone="success" className="rounded-full px-2">
                                All events ON
                              </Badge>
                            )}
                            {ch.shorts_comments_enabled === false && (
                              <Badge tone="neutral" className="rounded-full px-2">
                                Shorts OFF
                              </Badge>
                            )}
                            {ch.shorts_comments_enabled === true && (
                              <Badge tone="success" className="rounded-full px-2">
                                Shorts ON
                              </Badge>
                            )}
                            {ch.auto_reply_enabled === true && (
                              <Badge tone="success" className="rounded-full px-2">
                                Auto-comment ON
                              </Badge>
                            )}
                            {ch.auto_reply_enabled === false && (
                              <Badge tone="neutral" className="rounded-full px-2">
                                Auto-comment OFF
                              </Badge>
                            )}
                            {ch.custom_generation_prompt && (
                              <Badge tone="neutral" className="rounded-full px-2">
                                Custom prompt
                              </Badge>
                            )}
                            {ch.custom_tones && ch.custom_tones.length > 0 && (
                              <Badge tone="neutral" className="rounded-full px-2">
                                Custom tones ({ch.custom_tones.length})
                              </Badge>
                            )}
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
                          disabled={!settings}
                          title={!settings ? "Global settings could not be loaded. Refresh to edit." : undefined}
                          onClick={() => {
                            setEditingId(ch.id);
                            clearPromptTest();
                            setEditSaveError(null);
                            setVideoLink("");
                            setEditName(ch.display_name);
                            setEditCategory(ch.category);
                            const globalPrompt = settings?.custom_generation_prompt ?? settings?.default_generation_prompt ?? "";
                            const initialPrompt = ch.custom_generation_prompt ?? globalPrompt;
                            setEditCustomPrompt(initialPrompt);
                            setInheritPrompt(ch.custom_generation_prompt == null);
                            setEditCustomTones(
                              ch.custom_tones ? ch.custom_tones.map((t) => ({ ...t })) : null,
                            );
                            setPromptReview(null);
                            setEditAutoReply(ch.auto_reply_enabled ?? null);
                            setEditShortsComments(ch.shorts_comments_enabled ?? null);
                            setEditAutomation(ch.automation_enabled ?? null);
                          }}
                        >
                          Edit
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          loading={removingId === ch.id}
                          onClick={() => handleRemove(ch.id)}
                          className="border-red-500/40 bg-red-500/10 text-red-700 hover:bg-red-500/20 dark:text-red-300"
                        >
                          {removingId === ch.id ? "Removing..." : "Remove"}
                        </Button>
                      </div>
                    </div>

                    {isEditing && (
                      <div className="mt-3 space-y-3 border-t border-border pt-3">
                        <div className="grid gap-2.5 sm:grid-cols-2">
                          <div>
                            <Label htmlFor={`edit-name-${ch.id}`} className="mb-1 text-muted">
                              Display name
                            </Label>
                            <Input
                              id={`edit-name-${ch.id}`}
                              aria-label="Edit display name"
                              value={editName}
                              onChange={(e) => setEditName(e.target.value)}
                              placeholder="Display name"
                            />
                          </div>
                          <div>
                            <Label htmlFor={`edit-category-${ch.id}`} className="mb-1 text-muted">
                              Category
                            </Label>
                            <Input
                              id={`edit-category-${ch.id}`}
                              aria-label="Edit category"
                              value={editCategory}
                              onChange={(e) => setEditCategory(e.target.value)}
                              placeholder="Category"
                            />
                          </div>
                        </div>

                        <div className="space-y-3 rounded-md border border-border bg-surface-muted/30 p-3">
                          <div className="space-y-0.5">
                            <p className="text-xs font-semibold text-foreground">
                              Channel Overrides
                            </p>
                            <p className="text-[11px] text-muted">
                              Leave any option on Global to follow Settings, or configure an
                              override for this channel only.
                            </p>
                          </div>

                          <div className="grid gap-2.5 md:grid-cols-3">
                            <TriStateOverrideControl
                              label="All events"
                              description="Draft generation, alerts, and reply notifications for this channel."
                              value={editAutomation}
                              globalEnabled={settings?.automation_enabled ?? true}
                              onChange={setEditAutomation}
                            />
                            <TriStateOverrideControl
                              label="Short video comments"
                              description="Comment generation, suggestions, and alerts on YouTube Shorts."
                              value={editShortsComments}
                              globalEnabled={settings?.shorts_comments_enabled ?? true}
                              onChange={setEditShortsComments}
                            />
                            <TriStateOverrideControl
                              label="Auto-comment"
                              description="Auto-schedule the top draft on new videos from this channel."
                              value={editAutoReply}
                              globalEnabled={settings?.auto_reply_enabled ?? false}
                              onChange={setEditAutoReply}
                            />
                          </div>

                          <div className="space-y-3">
                            <PromptToneEditor
                              mode="channel"
                              promptText={editCustomPrompt}
                              inheritPrompt={inheritPrompt}
                              globalOrDefaultPrompt={
                                settings?.custom_generation_prompt ??
                                settings?.default_generation_prompt ??
                                ""
                              }
                              customTones={editCustomTones}
                              inheritedTones={
                                settings?.custom_tones ??
                                settings?.default_tones ??
                                DEFAULT_FALLBACK_TONES
                              }
                              disabled={savingEdit}
                              review={promptReview}
                              onPromptChange={(nextText, nextInherit) => {
                                setEditCustomPrompt(nextText);
                                setInheritPrompt(nextInherit);
                                setEditSaveError(null);
                              }}
                              onCustomTonesChange={(nextTones) => {
                                setEditCustomTones(nextTones);
                                setEditSaveError(null);
                              }}
                              onReviewChange={setPromptReview}
                              onTestClear={clearPromptTest}
                              markdownPreview={
                                editCustomPrompt.trim() ? (
                                  <details className="rounded-md border border-border p-3">
                                    <summary className="cursor-pointer text-xs font-medium">
                                      Preview prompt as Markdown
                                    </summary>
                                    <div className="mt-3">
                                      <MarkdownPreview text={editCustomPrompt} />
                                    </div>
                                  </details>
                                ) : null
                              }
                            />

                            <div className="space-y-2 rounded-md border border-border p-3">
                              <Label htmlFor={`test-video-${ch.id}`}>Test with a video link</Label>
                              <p className="text-xs text-muted">
                                Use a public video from this channel. Each test uses your daily
                                generation allowance and shows one initial batch without replacement
                                attempts. It does not save or publish comments.
                              </p>
                              <Input
                                id={`test-video-${ch.id}`}
                                type="url"
                                placeholder="https://www.youtube.com/watch?v=..."
                                value={videoLink}
                                onChange={(e) => {
                                  setVideoLink(e.target.value);
                                  clearPromptTest();
                                }}
                              />
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                loading={testingPrompt}
                                disabled={!videoLink.trim()}
                                onClick={() => handleTestPrompt(ch.id)}
                              >
                                {testingPrompt ? "Generating..." : "Generate preview"}
                              </Button>
                              {testError && (
                                <p role="alert" className="text-xs text-red-600 dark:text-red-400">
                                  {testError}
                                </p>
                              )}
                              {promptTest && (
                                <div role="status" className="space-y-3">
                                  <p className="text-xs font-medium">
                                    Preview for {promptTest.video_title}
                                  </p>
                                  {promptTest.issues.map((issue, index) => (
                                    <p
                                      className="text-xs text-amber-700 dark:text-amber-300"
                                      key={`${index}-${issue}`}
                                    >
                                      {issue}
                                    </p>
                                  ))}
                                  {promptTest.comments.map((comment) => (
                                    <div
                                      className="space-y-1 rounded border border-border p-2"
                                      key={comment.tone}
                                    >
                                      <p className="text-xs text-muted">
                                        {comment.tone} · AI estimate {comment.score}/100
                                      </p>
                                      <MarkdownPreview text={comment.text} />
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          </div>
                        </div>

                        {editSaveError && (
                          <div
                            ref={editErrorRef}
                            tabIndex={-1}
                            role="alert"
                            className="rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300 focus:outline-2 focus:outline-ring"
                          >
                            <strong>Could not save channel settings:</strong> {editSaveError}
                          </div>
                        )}

                        <div className="flex gap-1.5">
                          <Button
                            type="button"
                            size="sm"
                            loading={savingEdit}
                            onClick={() => handleSaveEdit(ch.id)}
                          >
                            {savingEdit ? "Saving..." : "Save"}
                          </Button>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={savingEdit}
                            onClick={() => {
                              setEditingId(null);
                              setEditSaveError(null);
                              setPromptReview(null);
                            }}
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
