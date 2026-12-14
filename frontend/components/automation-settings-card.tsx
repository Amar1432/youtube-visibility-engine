"use client";

import { useEffect, useState } from "react";
import { Check, SlidersHorizontal } from "lucide-react";
import {
  apiFetch,
  CustomToneItem,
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
import { cn } from "@/lib/utils";

const DEFAULT_FALLBACK_TONES: CustomToneItem[] = [
  { name: "funny", description: "light joke specific to the topic" },
  { name: "curious", description: "one concrete follow-up question" },
  { name: "insightful", description: "thoughtful implication from the source material" },
  { name: "contrarian", description: "respectful tradeoff or alternative explanation" },
  { name: "discussion", description: "invite others to share a relevant experience or perspective" },
];

const LANGUAGE_OPTIONS: Array<{
  value: "english" | "hindi" | "hinglish";
  label: string;
}> = [
  { value: "english", label: "English" },
  { value: "hindi", label: "Hindi (हिंदी)" },
  { value: "hinglish", label: "Hinglish (Roman Hindi + English)" },
];

export function AutomationSettingsCard({
  initialSettings,
  onUpdated,
}: {
  initialSettings?: PublishingSettings | null;
  onUpdated?: (updated: PublishingSettings) => void;
}) {
  const toast = useToast();
  const [settings, setSettings] = useState<PublishingSettings | null>(
    initialSettings ?? null,
  );
  const [pollingEnabled, setPollingEnabled] = useState<boolean>(
    initialSettings?.reply_polling_enabled ?? true,
  );
  const [pollSeconds, setPollSeconds] = useState<string>(
    String(initialSettings?.reply_check_interval_seconds ?? 300),
  );
  const [delaySeconds, setDelaySeconds] = useState<string>(
    String(initialSettings?.publish_delay_seconds ?? 60),
  );
  const [autoComment, setAutoComment] = useState<boolean>(
    initialSettings?.auto_reply_enabled ?? false,
  );
  const [autoLike, setAutoLike] = useState<boolean>(
    initialSettings?.auto_like_enabled ?? false,
  );
  const [shortsCommentsEnabled, setShortsCommentsEnabled] = useState<boolean>(
    initialSettings?.shorts_comments_enabled ?? true,
  );
  const [commentLanguage, setCommentLanguage] = useState<
    "english" | "hindi" | "hinglish"
  >(initialSettings?.comment_language ?? "english");
  const [suggestedCount, setSuggestedCount] = useState<string>(
    String(initialSettings?.suggested_comment_count ?? 5),
  );
  const [promptText, setPromptText] = useState<string>(
    initialSettings?.custom_generation_prompt ??
      initialSettings?.default_generation_prompt ??
      "",
  );
  const [customTones, setCustomTones] = useState<CustomToneItem[] | null>(
    initialSettings?.custom_tones
      ? initialSettings.custom_tones.map((t) => ({ ...t }))
      : null,
  );
  const [promptReview, setPromptReview] = useState<PromptReviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  function syncFromResponse(res: PublishingSettings) {
    setSettings(res);
    setPollingEnabled(res.reply_polling_enabled);
    setPollSeconds(String(res.reply_check_interval_seconds));
    setDelaySeconds(String(res.publish_delay_seconds));
    setAutoComment(Boolean(res.auto_reply_enabled));
    setAutoLike(Boolean(res.auto_like_enabled));
    setShortsCommentsEnabled(res.shorts_comments_enabled ?? true);
    setCommentLanguage(res.comment_language);
    setSuggestedCount(String(res.suggested_comment_count ?? 5));
    setPromptText(
      res.custom_generation_prompt ?? res.default_generation_prompt ?? "",
    );
    setCustomTones(
      res.custom_tones ? res.custom_tones.map((t) => ({ ...t })) : null,
    );
    setPromptReview(null);
  }

  useEffect(() => {
    if (initialSettings) {
      syncFromResponse(initialSettings);
      return;
    }

    let cancelled = false;
    apiFetch<PublishingSettings>("/api/settings")
      .then((res) => {
        if (!cancelled) syncFromResponse(res);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [initialSettings]);

  async function handleSave() {
    const validInteger = (value: string, min: number, max: number) =>
      /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) && Number(value) >= min && Number(value) <= max;
    if (!validInteger(suggestedCount, 1, 5) || !validInteger(pollSeconds, 60, 86400) || !validInteger(delaySeconds, 30, 300)) {
      setError("Enter whole numbers within the ranges shown for suggested comments, polling interval, and publish delay.");
      setSavedMsg(null);
      return;
    }
    const tonesError = validateCustomTonesList(customTones);
    if (tonesError) {
      setError(tonesError);
      setSavedMsg(null);
      return;
    }
    const trimmedPrompt = promptText.trim();
    const defaultPrompt = (settings?.default_generation_prompt ?? "").trim();
    const customPromptPayload =
      !trimmedPrompt || trimmedPrompt === defaultPrompt ? null : trimmedPrompt;
    const customTonesPayload = customTones
      ? customTones.map((t) => ({
          name: normalizeToneLabel(t.name),
          description: t.description.trim(),
        }))
      : null;

    if (customPromptPayload && promptText.length > 20000) {
      try {
        const rev = await apiFetch<PromptReviewResponse>("/api/channels/review-prompt", {
          method: "POST",
          body: JSON.stringify({
            custom_generation_prompt: promptText,
            custom_tones: customTonesPayload,
          }),
        });
        setPromptReview(rev);
        setError(rev.summary);
      } catch {
        setError("Prompt exceeds the 20,000-character limit.");
      }
      setSavedMsg(null);
      return;
    }

    setBusy(true);
    setError(null);
    setSavedMsg(null);

    try {
      const updated = await toast.track(
        apiFetch<PublishingSettings>("/api/settings", {
          method: "PATCH",
          body: JSON.stringify({
            reply_polling_enabled: pollingEnabled,
            reply_check_interval_seconds: Number(pollSeconds),
            publish_delay_seconds: Number(delaySeconds),
            auto_reply_enabled: autoComment,
            auto_like_enabled: autoLike,
            shorts_comments_enabled: shortsCommentsEnabled,
            comment_language: commentLanguage,
            suggested_comment_count: Number(suggestedCount),
            custom_generation_prompt: customPromptPayload,
            custom_tones: customTonesPayload,
          }),
        }),
        {
          pending: "Saving control panel settings...",
          success: "Draft and publishing settings saved.",
          error: (err) => (err instanceof Error ? err.message : "Failed to save settings"),
        },
      );
      syncFromResponse(updated);
      setSavedMsg("Draft and publishing settings saved.");
      onUpdated?.(updated);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to save settings",
      );
      if (customPromptPayload) {
        apiFetch<PromptReviewResponse>("/api/channels/review-prompt", {
          method: "POST",
          body: JSON.stringify({
            custom_generation_prompt: promptText,
            custom_tones: customTonesPayload,
          }),
        })
          .then((rev) => setPromptReview(rev))
          .catch(() => {});
      }
    } finally {
      setBusy(false);
    }
  }

  function handleDiscard() {
    if (!settings) return;
    syncFromResponse(settings);
    setError(null);
    setSavedMsg(null);
  }

  const isCustomPromptActive =
    Boolean(promptText.trim()) &&
    promptText.trim() !== (settings?.default_generation_prompt ?? "").trim();

  return (
    <Card className="space-y-4 p-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
            <h2 className="text-[15px] font-semibold">
              Drafts, Publishing &amp; Reply Polling
            </h2>
          </div>
          {settings && (
            <Badge
              tone={settings.publishing_enabled ? "success" : "neutral"}
              className="rounded-full px-2.5 py-0.5 text-xs"
            >
              <span
                className={cn(
                  "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                  settings.publishing_enabled ? "bg-emerald-500" : "bg-zinc-400",
                )}
              />
              {settings.publishing_enabled ? "Publishing ON" : "Publishing OFF"}
            </Badge>
          )}
        </div>
        <p className="text-xs text-muted">
          Set draft language, prompt rules, publish delays, and reply polling intervals.
        </p>
      </div>

      {error && (
        <p className="text-xs text-red-600 dark:text-red-400">{error}</p>
      )}
      {savedMsg && (
        <p className="text-xs text-emerald-700 dark:text-emerald-300">
          {savedMsg}
        </p>
      )}
      {settings?.automation_enabled === false && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
          Alerts, notifications, polling, and draft generation are currently stopped by your master
          switch in Connections &amp; Alerts. Re-enable it to resume automated runs.
        </p>
      )}
      {!settings?.publishing_enabled && (autoComment || autoLike) && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
          Auto-comment and auto-like only execute while a YouTube account is connected and
          Publishing is enabled in Settings.
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor="comment-language">Comment language</Label>
          <Select
            id="comment-language"
            value={commentLanguage}
            onChange={(e) =>
              setCommentLanguage(
                e.target.value as "english" | "hindi" | "hinglish",
              )
            }
          >
            {LANGUAGE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>
          <p className="text-xs text-muted">
            Applies to new drafts &amp; regenerated comments.
          </p>
        </div>

        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor="suggested-comment-count">Suggested comments (1–5)</Label>
          <Input
            id="suggested-comment-count"
            type="text"
            inputMode="numeric"
            value={suggestedCount}
            onChange={(e) => setSuggestedCount(e.target.value)}
            className="font-mono text-xs"
          />
          <p className="text-xs text-muted">
            Max suggestions generated per video (max 5).
          </p>
        </div>

        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor="reply-poll-interval">Reply polling interval (60–86,400s)</Label>
          <div className="flex h-8 w-full min-w-0 items-center overflow-hidden rounded-md border border-input bg-surface shadow-xs focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-ring">
            <input
              id="reply-poll-interval"
              type="text"
              inputMode="numeric"
              disabled={!pollingEnabled}
              value={pollSeconds}
              onChange={(e) => setPollSeconds(e.target.value)}
              className="h-full min-w-0 flex-1 border-0 bg-transparent px-2.5 font-mono text-xs text-foreground focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            />
            <span className="inline-flex h-full shrink-0 items-center border-l border-border bg-surface-muted px-2.5 font-mono text-xs text-muted">
              s
            </span>
          </div>
          <p className="text-xs text-muted">
            {pollingEnabled
              ? "Default 300s (5 min). Manual Check Replies always works."
              : "Background polling disabled; manual Check Replies still works."}
          </p>
        </div>

        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor="publish-delay">Publish delay (30–300s)</Label>
          <div className="flex h-8 w-full min-w-0 items-center overflow-hidden rounded-md border border-input bg-surface shadow-xs focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-ring">
            <input
              id="publish-delay"
              type="text"
              inputMode="numeric"
              value={delaySeconds}
              onChange={(e) => setDelaySeconds(e.target.value)}
              className="h-full min-w-0 flex-1 border-0 bg-transparent px-2.5 font-mono text-xs text-foreground focus:outline-none"
            />
            <span className="inline-flex h-full shrink-0 items-center border-l border-border bg-surface-muted px-2.5 font-mono text-xs text-muted">
              s
            </span>
          </div>
          <p className="text-xs text-muted">
            Delay between Publish and YouTube post.
          </p>
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border bg-surface-muted/40 p-3 transition-colors hover:bg-surface-muted/70">
          <input
            type="checkbox"
            checked={pollingEnabled}
            onChange={(e) => setPollingEnabled(e.target.checked)}
            className="mt-0.5 size-4 accent-primary"
          />
          <div className="text-[13px]">
            <span className="block font-medium">Enable comment polling</span>
            <span className="text-xs text-muted">
              Uncheck to disable automatic background YouTube reply polling.
            </span>
          </div>
        </label>

        <div className="flex items-start justify-between gap-3 rounded-md border border-border bg-surface-muted/40 p-3">
          <div className="text-[13px]">
            <label
              htmlFor="shorts-comments-switch"
              className="block cursor-pointer font-medium"
            >
              Comments &amp; alerts on Shorts
            </label>
            <span className="text-xs text-muted">
              {shortsCommentsEnabled
                ? "Enabled. Generates comment suggestions and sends alerts for short videos."
                : "Disabled. Skips comment generation, suggestions, and alerts for short videos."}
            </span>
          </div>
          <button
            id="shorts-comments-switch"
            type="button"
            role="switch"
            aria-checked={shortsCommentsEnabled}
            aria-label="Toggle comment generation and alerts for short videos"
            disabled={busy}
            onClick={() => setShortsCommentsEnabled((prev) => !prev)}
            className={cn(
              "relative mt-0.5 inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50",
              shortsCommentsEnabled ? "bg-emerald-600" : "border-border bg-surface-muted",
            )}
          >
            <span
              className={cn(
                "pointer-events-none inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform",
                shortsCommentsEnabled ? "translate-x-4" : "translate-x-0.5",
              )}
            />
          </button>
        </div>

        <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border bg-surface-muted/40 p-3 transition-colors hover:bg-surface-muted/70">
          <input
            type="checkbox"
            checked={autoComment}
            onChange={(e) => setAutoComment(e.target.checked)}
            className="mt-0.5 size-4 accent-primary"
          />
          <div className="text-[13px]">
            <span className="block font-medium">Auto-comment on new videos</span>
            <span className="text-xs text-muted">
              Disabled by default. Automatically schedules the highest-ranked draft on new videos.
            </span>
          </div>
        </label>

        <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border bg-surface-muted/40 p-3 transition-colors hover:bg-surface-muted/70">
          <input
            type="checkbox"
            checked={autoLike}
            onChange={(e) => setAutoLike(e.target.checked)}
            className="mt-0.5 size-4 accent-primary"
          />
          <div className="text-[13px]">
            <span className="block font-medium">Auto-like new videos</span>
            <span className="text-xs text-muted">
              Disabled by default. Automatically likes newly processed videos on YouTube.
            </span>
          </div>
        </label>
      </div>

      <PromptToneEditor
        mode="global"
        promptText={promptText}
        inheritPrompt={!isCustomPromptActive}
        globalOrDefaultPrompt={settings?.default_generation_prompt ?? ""}
        customTones={customTones}
        inheritedTones={settings?.default_tones ?? DEFAULT_FALLBACK_TONES}
        disabled={busy}
        review={promptReview}
        onPromptChange={(nextText) => {
          setPromptText(nextText);
          setSavedMsg(null);
          setError(null);
        }}
        onCustomTonesChange={(nextTones) => {
          setCustomTones(nextTones);
          setSavedMsg(null);
          setError(null);
        }}
        onReviewChange={setPromptReview}
      />

      {error && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
      {savedMsg && (
        <p role="status" className="text-xs text-emerald-700 dark:text-emerald-300">
          {savedMsg}
        </p>
      )}

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border pt-3">
        <Button
          type="button"
          variant="outline"
          disabled={busy || !settings}
          onClick={handleDiscard}
        >
          Discard
        </Button>
        <Button loading={busy} onClick={handleSave}>
          {!busy && <Check className="h-3.5 w-3.5" />}
          {busy ? "Saving..." : "Save Control Panel Settings"}
        </Button>
      </div>
    </Card>
  );
}
