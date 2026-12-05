"use client";

import { useEffect, useState } from "react";
import { apiFetch, PublishingSettings } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";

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
  const [settings, setSettings] = useState<PublishingSettings | null>(
    initialSettings ?? null,
  );
  const [pollingEnabled, setPollingEnabled] = useState<boolean>(
    initialSettings?.reply_polling_enabled ?? true,
  );
  const [pollSeconds, setPollSeconds] = useState<number>(
    initialSettings?.reply_check_interval_seconds ?? 300,
  );
  const [delaySeconds, setDelaySeconds] = useState<number>(
    initialSettings?.publish_delay_seconds ?? 60,
  );
  const [autoReply, setAutoReply] = useState<boolean>(
    initialSettings?.auto_reply_enabled ?? false,
  );
  const [autoLike, setAutoLike] = useState<boolean>(
    initialSettings?.auto_like_enabled ?? false,
  );
  const [commentLanguage, setCommentLanguage] = useState<
    "english" | "hindi" | "hinglish"
  >(initialSettings?.comment_language ?? "english");
  const [promptText, setPromptText] = useState<string>(
    initialSettings?.custom_generation_prompt ??
      initialSettings?.default_generation_prompt ??
      "",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  function syncFromResponse(res: PublishingSettings) {
    setSettings(res);
    setPollingEnabled(res.reply_polling_enabled);
    setPollSeconds(res.reply_check_interval_seconds);
    setDelaySeconds(res.publish_delay_seconds);
    setAutoReply(res.auto_reply_enabled);
    setAutoLike(res.auto_like_enabled);
    setCommentLanguage(res.comment_language);
    setPromptText(
      res.custom_generation_prompt ?? res.default_generation_prompt ?? "",
    );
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
    setBusy(true);
    setError(null);
    setSavedMsg(null);
    const trimmedPrompt = promptText.trim();
    const defaultPrompt = (settings?.default_generation_prompt ?? "").trim();
    const customPromptPayload =
      !trimmedPrompt || trimmedPrompt === defaultPrompt ? null : trimmedPrompt;

    try {
      const updated = await apiFetch<PublishingSettings>("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({
          reply_polling_enabled: pollingEnabled,
          reply_check_interval_seconds: Math.max(
            60,
            Math.min(86400, pollSeconds),
          ),
          publish_delay_seconds: Math.max(30, Math.min(300, delaySeconds)),
          auto_reply_enabled: autoReply,
          auto_like_enabled: autoLike,
          comment_language: commentLanguage,
          custom_generation_prompt: customPromptPayload,
        }),
      });
      syncFromResponse(updated);
      setSavedMsg("Automation, language, prompt, and polling settings saved.");
      onUpdated?.(updated);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to save settings",
      );
    } finally {
      setBusy(false);
    }
  }

  function handleResetPrompt() {
    if (!settings?.default_generation_prompt) return;
    setPromptText(settings.default_generation_prompt);
    setSavedMsg(null);
  }

  const isCustomPromptActive =
    Boolean(promptText.trim()) &&
    promptText.trim() !== (settings?.default_generation_prompt ?? "").trim();

  return (
    <Card className="p-5 space-y-5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="font-semibold">
            Automation, Language, Prompt &amp; Polling
          </h2>
          <p className="text-sm text-muted">
            Configure comment language, generation prompt, reply polling,
            publish delay, and opt-in auto-reply / auto-like.
          </p>
        </div>
        {settings && (
          <Badge tone={settings.publishing_enabled ? "success" : "neutral"}>
            {settings.publishing_enabled
              ? "Publishing ON"
              : "Publishing OFF"}
          </Badge>
        )}
      </div>

      {!settings?.publishing_enabled && (autoReply || autoLike) && (
        <p className="text-xs text-amber-700 dark:text-amber-300">
          Note: Auto-reply and auto-like only execute while a YouTube account is
          connected and Publishing is enabled in Settings.
        </p>
      )}

      {error && (
        <p className="text-xs text-red-600 dark:text-red-400">{error}</p>
      )}
      {savedMsg && (
        <p className="text-xs text-emerald-700 dark:text-emerald-300">
          {savedMsg}
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted">
            Comment language
          </label>
          <select
            value={commentLanguage}
            onChange={(e) =>
              setCommentLanguage(
                e.target.value as "english" | "hindi" | "hinglish",
              )
            }
            className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-foreground"
          >
            {LANGUAGE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-muted">
            Applies to new drafts and regenerated comments.
          </p>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-muted">
            Reply polling interval (seconds, 60–86400)
          </label>
          <input
            type="number"
            min={60}
            max={86400}
            disabled={!pollingEnabled}
            value={pollSeconds}
            onChange={(e) => setPollSeconds(Number(e.target.value) || 300)}
            className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-foreground disabled:opacity-50"
          />
          <p className="mt-1 text-xs text-muted">
            {pollingEnabled
              ? "Default 300s (5 min). 1 batched API call per 50 comments."
              : "Background polling is disabled; manual Check Replies still works."}
          </p>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-muted">
            Publish delay (seconds, 30–300)
          </label>
          <input
            type="number"
            min={30}
            max={300}
            value={delaySeconds}
            onChange={(e) => setDelaySeconds(Number(e.target.value) || 60)}
            className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-foreground"
          />
          <p className="mt-1 text-xs text-muted">
            Delay before an auto-scheduled comment is posted to YouTube.
          </p>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <label className="flex items-start gap-3 rounded-lg border border-border p-3 cursor-pointer">
          <input
            type="checkbox"
            checked={pollingEnabled}
            onChange={(e) => setPollingEnabled(e.target.checked)}
            className="mt-0.5 h-4 w-4"
          />
          <div className="text-sm">
            <span className="font-medium block">Enable comment polling</span>
            <span className="text-xs text-muted">
              Uncheck to disable automatic background YouTube reply polling.
            </span>
          </div>
        </label>

        <label className="flex items-start gap-3 rounded-lg border border-border p-3 cursor-pointer">
          <input
            type="checkbox"
            checked={autoReply}
            onChange={(e) => setAutoReply(e.target.checked)}
            className="mt-0.5 h-4 w-4"
          />
          <div className="text-sm">
            <span className="font-medium block">
              Auto-reply (most relevant)
            </span>
            <span className="text-xs text-muted">
              Automatically schedules the highest-relevance draft on new
              videos.
            </span>
          </div>
        </label>

        <label className="flex items-start gap-3 rounded-lg border border-border p-3 cursor-pointer">
          <input
            type="checkbox"
            checked={autoLike}
            onChange={(e) => setAutoLike(e.target.checked)}
            className="mt-0.5 h-4 w-4"
          />
          <div className="text-sm">
            <span className="font-medium block">Auto-like new videos</span>
            <span className="text-xs text-muted">
              Automatically likes newly processed videos from monitored
              channels.
            </span>
          </div>
        </label>
      </div>

      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="text-xs font-medium text-muted">
            Comment generation prompt{" "}
            {isCustomPromptActive ? "(custom)" : "(default)"}
          </label>
          <Button
            variant="outline"
            type="button"
            disabled={!isCustomPromptActive || busy}
            onClick={handleResetPrompt}
          >
            Reset to Default
          </Button>
        </div>
        <textarea
          rows={8}
          value={promptText}
          onChange={(e) => setPromptText(e.target.value)}
          className="w-full rounded-lg border border-border bg-surface p-3 font-mono text-xs text-foreground"
          placeholder="System prompt for comment generation..."
        />
        <p className="text-xs text-muted">
          Keep the JSON output structure (&quot;context&quot; and
          &quot;comments&quot;). The selected language requirement is appended
          automatically.
        </p>
      </div>

      <div className="flex justify-end">
        <Button disabled={busy} onClick={handleSave}>
          {busy ? "Saving..." : "Save Control Panel Settings"}
        </Button>
      </div>
    </Card>
  );
}
