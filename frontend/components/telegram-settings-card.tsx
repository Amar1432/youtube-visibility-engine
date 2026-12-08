"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Send } from "lucide-react";
import { Badge, Button, Card, Input, Label } from "@/components/ui";
import { apiFetch, type TelegramSettings } from "@/lib/api";
import { cn, formatKolkataDateTime } from "@/lib/utils";

const endpoint = "/api/settings/telegram";

const labels: Record<TelegramSettings["status"], string> = {
  unavailable: "Unavailable",
  disconnected: "Disconnected",
  unpaired: "Bot connected",
  pairing: "Waiting for chat",
  verify_chat: "Confirm destination",
  connected: "Chat confirmed",
};

interface Pairing {
  command: string;
  expires_at: string;
}

export function TelegramSettingsCard({
  onStatusChange,
}: {
  onStatusChange?: (status: TelegramSettings["status"]) => void;
}) {
  const [settings, setSettings] = useState<TelegramSettings | null>(null);
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    apiFetch<TelegramSettings>(endpoint, { signal: controller.signal })
      .then((res) => {
        setSettings(res);
        onStatusChange?.(res.status);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("Could not load Telegram settings.");
      });
    return () => controller.abort();
  }, [onStatusChange]);

  function applySettings(next: TelegramSettings) {
    setSettings(next);
    onStatusChange?.(next.status);
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setFeedback("");
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Telegram settings could not be updated.");
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    const current = await apiFetch<TelegramSettings>(endpoint);
    applySettings(current);
    if (current.status !== "pairing") setPairing(null);
  }

  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const token = new FormData(form).get("bot-token");
    form.reset();
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint, {
        method: "PUT",
        body: JSON.stringify({ token }),
      });
      setPairing(null);
      applySettings(result);
    });
  }

  function startPairing() {
    void run(async () => {
      const result = await apiFetch<Pairing>(endpoint + "/pairing", { method: "POST" });
      setPairing(result);
      await refresh();
    });
  }

  function confirmChat() {
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint + "/pairing/confirm", {
        method: "POST",
        body: JSON.stringify({ pairing_id: settings?.pairing_id }),
      });
      applySettings(result);
      setPairing(null);
    });
  }

  function savePreferences(key: "draft_alerts" | "reply_alerts", checked: boolean) {
    if (!settings) return;
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint, {
        method: "PATCH",
        body: JSON.stringify({
          draft_alerts: settings.draft_alerts,
          reply_alerts: settings.reply_alerts,
          [key]: checked,
        }),
      });
      applySettings(result);
    });
  }

  function testAlert() {
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint + "/test", { method: "POST" });
      applySettings(result);
      if (!result.last_error) setFeedback("Test alert sent.");
    });
  }

  function disconnect() {
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint, { method: "DELETE" });
      setPairing(null);
      applySettings(result);
    });
  }

  return (
    <Card id="telegram-alerts" className="space-y-3.5 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-start gap-3">
          <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface-muted text-muted">
            <Send className="h-3.5 w-3.5" />
          </span>
          <div>
            <h2 className="text-sm font-semibold">Telegram Alerts</h2>
            <p className="mt-0.5 text-xs text-muted">
              Connect a dedicated bot through BotFather to receive review notifications and draft alerts.
            </p>
          </div>
        </div>
        {settings && (
          <Badge tone={settings.status === "connected" ? "success" : "neutral"}>
            <span
              className={cn(
                "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                settings.status === "connected" ? "bg-emerald-500" : "bg-zinc-400",
              )}
            />
            {labels[settings.status]}
          </Badge>
        )}
      </div>

      {(error || settings?.last_error) && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {error || settings?.last_error}
        </p>
      )}
      {feedback && <p role="status" className="text-xs text-emerald-700 dark:text-emerald-300">{feedback}</p>}
      {!settings && !error && <p role="status" className="text-[13px] text-muted">Loading Telegram settings…</p>}
      {!settings && error && (
        <Button variant="outline" size="sm" onClick={() => run(refresh)} disabled={busy}>
          Try again
        </Button>
      )}

      {settings && (
        <form onSubmit={connect} className="space-y-2 border-t border-border pt-3.5">
          <Label htmlFor="telegram-bot-token">
            {settings.bot_username ? "Replace or rotate bot token" : "BotFather token"}
          </Label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id="telegram-bot-token"
              aria-describedby="telegram-token-help"
              name="bot-token"
              type="password"
              autoComplete="off"
              placeholder="Enter BotFather API token (e.g., 123456:ABC-DEF...)"
              maxLength={128}
              required
              disabled={busy}
            />
            <Button type="submit" variant="secondary" className="shrink-0" disabled={busy}>
              <Send className="h-3.5 w-3.5" />
              {settings.bot_username ? "Replace token" : "Connect bot"}
            </Button>
          </div>
          {settings.bot_username ? (
            <p id="telegram-token-help" className="text-xs text-muted">
              Replacing the token requires pairing the private chat again.
            </p>
          ) : (
            <div
              id="telegram-token-help"
              className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-border bg-surface-muted/40 px-3 py-2 text-xs text-muted"
            >
              <span>
                1. Message <span className="font-mono text-foreground">@BotFather</span> on Telegram
              </span>
              <span>
                2. Send <span className="font-mono text-foreground">/newbot</span>
              </span>
              <span>3. Paste the bot token here to link.</span>
            </div>
          )}
        </form>
      )}

      {settings?.bot_username && (
        <div className="space-y-3 border-t border-border pt-3.5">
          <a
            className="text-[13px] font-medium underline underline-offset-4"
            href={`https://t.me/${settings.bot_username}`}
            target="_blank"
            rel="noreferrer"
          >
            Open @{settings.bot_username} in Telegram
          </a>

          {pairing && settings.status === "pairing" && (
            <div className="space-y-2">
              <p className="text-[13px] text-muted">Send this command in a private chat with the bot.</p>
              <code className="block select-all break-all rounded-md bg-surface-muted p-2 text-xs">
                {pairing.command}
              </code>
              <p className="text-xs text-muted">
                Expires {formatKolkataDateTime(pairing.expires_at)}
              </p>
            </div>
          )}

          {settings.status === "verify_chat" && (
            <div className="space-y-2">
              <p className="text-[13px]">
                Confirm {settings.chat_label} (chat {settings.chat_id}) to allow alerts.
              </p>
              <Button size="sm" onClick={confirmChat} disabled={busy}>
                Confirm private chat
              </Button>
            </div>
          )}

          {settings.status === "connected" && (
            <div className="space-y-2.5">
              <p className="text-[13px] text-muted">
                Alerts go to {settings.chat_label} (chat {settings.chat_id}).
              </p>
              <fieldset className="flex flex-wrap gap-4" disabled={busy}>
                <legend className="mb-1.5 text-xs font-medium">Notifications</legend>
                <label className="flex items-center gap-2 text-[13px]">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary"
                    checked={settings.draft_alerts}
                    onChange={(event) => savePreferences("draft_alerts", event.target.checked)}
                  />
                  Draft-ready alerts
                </label>
                <label className="flex items-center gap-2 text-[13px]">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary"
                    checked={settings.reply_alerts}
                    onChange={(event) => savePreferences("reply_alerts", event.target.checked)}
                  />
                  Reply alerts
                </label>
              </fieldset>
              <Button variant="outline" size="sm" onClick={testAlert} disabled={busy}>
                Send test alert
              </Button>
            </div>
          )}

          <div className="flex flex-wrap gap-1.5">
            {settings.status === "pairing" && (
              <Button variant="outline" size="sm" onClick={() => run(refresh)} disabled={busy}>
                Check for chat
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={startPairing} disabled={busy}>
              {settings.status === "connected"
                ? "Change private chat"
                : settings.status === "unpaired"
                  ? "Generate pairing code"
                  : "Generate new code"}
            </Button>
            <Button variant="danger" size="sm" onClick={disconnect} disabled={busy}>
              Disconnect bot
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}
