"use client";

import { ArrowRight, Check, CheckCircle2, Play, Radio, Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { Badge, Button, buttonVariants, Card, Input } from "@/components/ui";
import { useToast } from "@/components/toast-provider";
import { apiFetch, type Channel, type PublishingSettings, type TelegramSettings } from "@/lib/api";
import { cn } from "@/lib/utils";

export default function OnboardingPage() {
  const toast = useToast();
  const [channels, setChannels] = useState<Channel[]>();
  const [settings, setSettings] = useState<PublishingSettings>();
  const [telegram, setTelegram] = useState<TelegramSettings | null>(null);
  const [loadError, setLoadError] = useState("");
  const [channelId, setChannelId] = useState("");
  const [followError, setFollowError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    Promise.all([
      apiFetch<Channel[]>("/api/channels", options),
      apiFetch<PublishingSettings>("/api/settings", options),
      apiFetch<TelegramSettings>("/api/settings/telegram", options).catch(() => null),
    ])
      .then(([savedChannels, savedSettings, savedTelegram]) => {
        setTelegram(savedTelegram);
        setChannels(savedChannels);
        setSettings(savedSettings);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setLoadError("Could not load workspace setup. Refresh to try again.");
        }
      });
    return () => controller.abort();
  }, []);

  async function follow(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setFollowError("");
    try {
      const created = await toast.track(
        apiFetch<Channel>("/api/channels", {
          method: "POST",
          body: JSON.stringify({ youtube_channel_id: channelId.trim() }),
        }),
        {
          pending: "Following channel...",
          success: (ch) => `Following ${ch.display_name}.`,
          error: (err) =>
            err instanceof Error ? err.message : "Could not follow this channel.",
        },
      );
      setChannels((current) => [created, ...(current ?? [])]);
      setChannelId("");
    } catch (err) {
      setFollowError(err instanceof Error ? err.message : "Could not follow this channel.");
    } finally {
      setSaving(false);
    }
  }

  const firstFollow = channels?.[0];
  const youtubeConnected = Boolean(settings?.connected);
  const telegramConnected = telegram?.status === "connected";
  const configuredCount =
    (firstFollow ? 1 : 0) + (youtubeConnected ? 1 : 0) + (telegramConnected ? 1 : 0);
  const progressPct = Math.round((configuredCount / 3) * 100);

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <header className="flex flex-col gap-3 pb-1 md:flex-row md:items-end md:justify-between">
        <div className="space-y-1">
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Workspace setup</h1>
          <p className="max-w-2xl text-[13px] text-muted">
            Follow a channel to start your review queue. Set up publishing and alerts when you need
            them.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {channels && (
            <Badge
              tone={firstFollow ? "success" : "neutral"}
              className="gap-1.5 rounded-full px-2.5"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  firstFollow ? "bg-emerald-500" : "bg-muted",
                )}
              />
              {firstFollow ? "Ready for review" : "Setup in progress"}
            </Badge>
          )}
          <Link href="/queue" className={buttonVariants({ variant: "primary" })}>
            Open approval queue
            <ArrowRight aria-hidden="true" className="size-4" />
          </Link>
        </div>
      </header>

      {loadError ? (
        <Card className="border-red-500/40 p-4 text-[13px] text-red-700 dark:text-red-400">
          {loadError}
        </Card>
      ) : !channels ? (
        <Card className="p-4 text-[13px] text-muted" role="status">
          Loading workspace setup…
        </Card>
      ) : (
        <>
          <Card className="space-y-2.5 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[15px] font-semibold tracking-tight">Setup Progress</h2>
              <span
                className={cn(
                  "text-xs font-medium tabular-nums",
                  firstFollow ? "text-emerald-600 dark:text-emerald-400" : "text-muted",
                )}
              >
                {configuredCount} of 3 configured
                {firstFollow ? " · Core setup complete" : ""}
              </span>
            </div>
            <p className="text-[13px] text-muted">
              {firstFollow && youtubeConnected
                ? "Monitoring is active and publishing is linked. Telegram alerts are optional."
                : firstFollow
                  ? "Channel monitoring is active. YouTube publishing and Telegram alerts are optional until you need them."
                  : "Follow at least one public YouTube channel to begin detecting videos and generating drafts."}
            </p>
            <div
              className="h-2 w-full overflow-hidden rounded-full bg-surface-muted"
              role="progressbar"
              aria-valuenow={progressPct}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Workspace setup progress"
            >
              <div
                className="h-full rounded-full bg-emerald-500 transition-all"
                style={{ width: `${Math.max(configuredCount > 0 ? 6 : 0, progressPct)}%` }}
              />
            </div>
          </Card>

          <ol className="space-y-3">
            <li>
              <Card
                className={cn(
                  "flex flex-col justify-between gap-4 border-l-[3px] p-4 sm:flex-row sm:items-center",
                  firstFollow ? "border-l-emerald-500" : "border-l-amber-500",
                )}
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <span
                    className={cn(
                      "mt-0.5 grid size-8 shrink-0 place-items-center rounded-full border",
                      firstFollow
                        ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                        : "border-border bg-surface-muted text-muted",
                    )}
                  >
                    {firstFollow ? (
                      <Check aria-hidden="true" className="size-4" />
                    ) : (
                      <Radio aria-hidden="true" className="size-4" />
                    )}
                  </span>
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h3 className="text-sm font-semibold">Follow your first channel</h3>
                      {firstFollow && (
                        <Badge tone="success" className="rounded-full px-2">
                          Complete
                        </Badge>
                      )}
                      <Badge className="rounded-full px-2">Required</Badge>
                    </div>
                    {firstFollow ? (
                      <p className="break-words text-[13px] text-muted">
                        Following {firstFollow.display_name} ·{" "}
                        {firstFollow.subscription?.status === "active"
                          ? "Live WebSub monitoring is active."
                          : "Monitoring is pending."}
                      </p>
                    ) : (
                      <form onSubmit={follow} className="mt-2.5 space-y-2">
                        <label
                          htmlFor="first-channel"
                          className="block text-xs font-medium text-muted"
                        >
                          Public YouTube channel
                        </label>
                        <div className="flex flex-col gap-2 sm:flex-row">
                          <Input
                            id="first-channel"
                            placeholder="Channel ID, @handle, or URL"
                            value={channelId}
                            onChange={(event) => setChannelId(event.target.value)}
                            required
                          />
                          <Button
                            type="submit"
                            loading={saving}
                            disabled={!channelId.trim()}
                            className="shrink-0"
                          >
                            {saving ? "Following…" : "Follow channel"}
                          </Button>
                        </div>
                        {followError && (
                          <p role="alert" className="text-xs text-red-700 dark:text-red-400">
                            {followError}
                          </p>
                        )}
                      </form>
                    )}
                  </div>
                </div>

                {firstFollow && (
                  <div className="flex shrink-0 items-center pl-11 sm:justify-end sm:pl-0">
                    <Link
                      href="/channels"
                      className={buttonVariants({ variant: "outline", size: "sm" })}
                    >
                      Manage channels
                      <ArrowRight className="size-3" aria-hidden="true" />
                    </Link>
                  </div>
                )}
              </Card>
            </li>

            <li>
              <Card
                className={cn(
                  "flex flex-col justify-between gap-4 p-4 sm:flex-row sm:items-center",
                  youtubeConnected && "border-l-[3px] border-l-emerald-500",
                )}
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <div className="mt-0.5 flex shrink-0 items-center gap-1.5" aria-hidden="true">
                    <span
                      className={cn(
                        "grid size-8 place-items-center rounded-full border font-mono text-xs",
                        youtubeConnected
                          ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                          : "border-border bg-surface-muted text-muted",
                      )}
                    >
                      {youtubeConnected ? <Check className="size-4" /> : "2"}
                    </span>
                    <span
                      className={cn(
                        "grid size-6 place-items-center rounded-md border",
                        youtubeConnected
                          ? "border-red-500/30 bg-red-500/15 text-red-500"
                          : "border-border bg-surface-muted text-muted",
                      )}
                    >
                      <Play className="size-3 fill-current" />
                    </span>
                  </div>
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h3 className="text-sm font-semibold">YouTube publishing</h3>
                      <Badge
                        tone={youtubeConnected ? "success" : "neutral"}
                        className="rounded-full px-2"
                      >
                        {youtubeConnected ? "Connected" : "Optional"}
                      </Badge>
                    </div>
                    <p className="break-words text-[13px] text-muted">
                      {youtubeConnected
                        ? `Connected as ${settings?.posting_channel_name ?? "your channel"} · Explicit publish confirmation enabled.`
                        : "Connect the YouTube channel you’ll use for publishing."}
                    </p>
                  </div>
                </div>

                <div className="flex shrink-0 items-center pl-16 sm:justify-end sm:pl-0">
                  <Link
                    href="/settings#youtube-publishing"
                    className={buttonVariants({ variant: "outline", size: "sm" })}
                  >
                    Publishing settings
                    <ArrowRight className="size-3" aria-hidden="true" />
                  </Link>
                </div>
              </Card>
            </li>

            <li>
              <Card
                className={cn(
                  "flex flex-col justify-between gap-4 p-4 sm:flex-row sm:items-center",
                  telegramConnected && "border-l-[3px] border-l-emerald-500",
                )}
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <div className="mt-0.5 flex shrink-0 items-center gap-1.5" aria-hidden="true">
                    <span
                      className={cn(
                        "grid size-8 place-items-center rounded-full border font-mono text-xs",
                        telegramConnected
                          ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                          : "border-border bg-surface-muted text-muted",
                      )}
                    >
                      {telegramConnected ? <Check className="size-4" /> : "3"}
                    </span>
                    <span className="grid size-6 place-items-center rounded-md border border-border bg-surface-muted text-muted">
                      <Send className="size-3" />
                    </span>
                  </div>
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h3 className="text-sm font-semibold">Telegram alerts</h3>
                      <Badge
                        tone={telegramConnected ? "success" : "neutral"}
                        className="rounded-full px-2"
                      >
                        {telegramConnected ? "Connected" : "Optional"}
                      </Badge>
                    </div>
                    <p className="text-[13px] text-muted">
                      {telegramConnected
                        ? `Paired with ${telegram?.chat_label}.`
                        : "Connect your BotFather bot and pair a private chat for draft-ready and reply alerts."}
                    </p>
                  </div>
                </div>

                <div className="flex shrink-0 items-center pl-16 sm:justify-end sm:pl-0">
                  <Link
                    href="/settings#telegram-alerts"
                    className={buttonVariants({ variant: "outline", size: "sm" })}
                  >
                    {telegramConnected ? "Telegram settings" : "Connect Telegram"}
                    <ArrowRight className="size-3" aria-hidden="true" />
                  </Link>
                </div>
              </Card>
            </li>
          </ol>

          {firstFollow && (
            <Card className="flex flex-col justify-between gap-3 border-emerald-500/40 bg-emerald-500/[0.04] p-3.5 sm:flex-row sm:items-center">
              <div className="flex items-center gap-2.5 min-w-0">
                <span
                  className="grid size-6 shrink-0 place-items-center rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                  aria-hidden="true"
                >
                  <CheckCircle2 className="size-4" />
                </span>
                <p className="text-[13px] text-foreground">
                  Your workspace is ready — drafts will appear automatically as new videos are
                  detected.
                </p>
              </div>

              <Link
                href="/queue"
                className={cn(buttonVariants({ variant: "primary" }), "shrink-0")}
              >
                Open Approval Queue
                <ArrowRight className="size-4" aria-hidden="true" />
              </Link>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
