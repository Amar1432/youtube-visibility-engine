"use client";

import { ArrowRight, Check, Radio, Send, Play } from "lucide-react";
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { Badge, Button, Card, Input } from "@/components/ui";
import { apiFetch, type Channel, type PublishingSettings, type TelegramSettings } from "@/lib/api";

export default function OnboardingPage() {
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
    ]).then(([savedChannels, savedSettings, savedTelegram]) => {
      setTelegram(savedTelegram);
      setChannels(savedChannels);
      setSettings(savedSettings);
    }).catch(() => {
      if (!controller.signal.aborted) setLoadError("Could not load workspace setup. Refresh to try again.");
    });
    return () => controller.abort();
  }, []);

  async function follow(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setFollowError("");
    try {
      const created = await apiFetch<Channel>("/api/channels", {
        method: "POST",
        body: JSON.stringify({ youtube_channel_id: channelId.trim() }),
      });
      setChannels((current) => [created, ...(current ?? [])]);
      setChannelId("");
    } catch (err) {
      setFollowError(err instanceof Error ? err.message : "Could not follow this channel.");
    } finally {
      setSaving(false);
    }
  }

  const firstFollow = channels?.[0];
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <header className="border-b border-border pb-6">
        <h1 className="text-3xl font-semibold tracking-tight">Workspace setup</h1>
        <p className="mt-2 text-sm text-muted">Follow a channel to start your review queue. Set up publishing and alerts when you need them.</p>
      </header>
      {loadError ? <p role="alert" className="text-sm text-red-700 dark:text-red-400">{loadError}</p> : !channels ? (
        <p role="status" className="text-sm text-muted">Loading workspace setup…</p>
      ) : (
        <ol className="space-y-3">
          <li>
            <Card className="p-5 sm:p-6">
              <div className="flex items-start gap-4">
                <span className="grid size-10 shrink-0 place-items-center rounded-lg bg-surface-muted">
                  {firstFollow ? <Check aria-hidden="true" className="size-5" /> : <Radio aria-hidden="true" className="size-5" />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-semibold">Follow your first channel</h2>
                    {firstFollow && <Badge tone="success">Complete</Badge>}
                  </div>
                  {firstFollow ? (
                    <>
                      <p className="mt-1 break-words text-sm text-muted">
                        Following {firstFollow.display_name}.
                        {firstFollow.subscription?.status === "active"
                          ? " Monitoring is active."
                          : " Monitoring is pending."}
                      </p>
                      <Link href="/channels" className="mt-3 inline-block text-sm underline underline-offset-4">Manage channels</Link>
                    </>
                  ) : (
                    <form onSubmit={follow} className="mt-3 space-y-2">
                      <label htmlFor="first-channel" className="block text-sm text-muted">Public YouTube channel</label>
                      <div className="flex flex-col gap-2 sm:flex-row">
                        <Input id="first-channel" placeholder="Channel ID, @handle, or URL" value={channelId}
                          onChange={(event) => setChannelId(event.target.value)} required />
                        <Button type="submit" disabled={saving || !channelId.trim()} className="shrink-0">
                          {saving ? "Following…" : "Follow channel"}
                        </Button>
                      </div>
                      {followError && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{followError}</p>}
                    </form>
                  )}
                </div>
              </div>
            </Card>
          </li>
          <li>
            <Card className="flex items-start gap-4 p-5 sm:p-6">
              <Play aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-muted" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="font-semibold">YouTube publishing</h2>
                  <Badge tone={settings?.connected ? "success" : "neutral"}>{settings?.connected ? "Connected" : "Optional"}</Badge>
                </div>
                <p className="mt-1 break-words text-sm text-muted">
                  {settings?.connected ? `Connected as ${settings.posting_channel_name ?? "your channel"}.` : "Connect the YouTube channel you’ll use for publishing."}
                </p>
                <Link href="/settings#youtube-publishing" className="mt-2 inline-block text-sm underline underline-offset-4">Publishing settings</Link>
              </div>
            </Card>
          </li>
          <li>
            <Card className="flex items-start gap-4 p-5 sm:p-6">
              <Send aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-muted" />
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="font-semibold">Telegram alerts</h2>
                  <Badge tone={telegram?.status === "connected" ? "success" : "neutral"}>
                    {telegram?.status === "connected" ? "Connected" : "Optional"}
                  </Badge>
                </div>
                <p className="mt-1 text-sm text-muted">
                  {telegram?.status === "connected"
                    ? `Paired with ${telegram.chat_label}.`
                    : "Connect your bot and pair a private chat."}
                </p>
                <Link href="/settings#telegram-alerts" className="mt-2 inline-block text-sm underline underline-offset-4">
                  Telegram settings
                </Link>
              </div>
            </Card>
          </li>
        </ol>
      )}
      <Link href="/queue" className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground focus-visible:outline-2 focus-visible:outline-offset-2">
        Open approval queue <ArrowRight aria-hidden="true" className="size-4" />
      </Link>
    </div>
  );
}
