"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Badge, Button, Card, Input } from "@/components/ui";
import { apiFetch, type TelegramSettings } from "@/lib/api";
import { formatKolkataDateTime } from "@/lib/utils";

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

export function TelegramSettingsCard() {
  const [settings, setSettings] = useState<TelegramSettings | null>(null);
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    apiFetch<TelegramSettings>(endpoint, { signal: controller.signal })
      .then(setSettings)
      .catch(() => {
        if (!controller.signal.aborted) setError("Could not load Telegram settings.");
      });
    return () => controller.abort();
  }, []);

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
    setSettings(current);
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
      setSettings(result);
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
      setSettings(result);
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
      setSettings(result);
    });
  }

  function testAlert() {
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint + "/test", { method: "POST" });
      setSettings(result);
      if (!result.last_error) setFeedback("Test alert sent.");
    });
  }

  function disconnect() {
    void run(async () => {
      const result = await apiFetch<TelegramSettings>(endpoint, { method: "DELETE" });
      setPairing(null);
      setSettings(result);
    });
  }

  return (
    <Card id="telegram-alerts" className="space-y-3.5 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h2 className="text-sm font-semibold">Telegram alerts</h2>
        {settings && (
          <Badge tone={settings.status === "connected" ? "success" : "neutral"}>
            {labels[settings.status]}
          </Badge>
        )}
      </div>

      {(error || settings?.last_error) && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {error || settings?.last_error}
        </p>
      )}
      {feedback && <p role="status" className="text-xs text-muted">{feedback}</p>}
      {!settings && !error && <p role="status" className="text-[13px] text-muted">Loading Telegram settings…</p>}
      {!settings && error && (
        <Button variant="outline" size="sm" onClick={() => run(refresh)} disabled={busy}>Try again</Button>
      )}

      {settings && (
        <form onSubmit={connect} className="space-y-2">
          <label htmlFor="telegram-bot-token" className="block text-xs font-medium">
            {settings.bot_username ? "Replace or rotate bot token" : "BotFather token"}
          </label>
          <p id="telegram-token-help" className="text-xs text-muted">
            {settings.bot_username
              ? "Replacing the token requires pairing the chat again."
              : "Create a dedicated bot with BotFather to connect a private chat."}
          </p>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id="telegram-bot-token"
              aria-describedby="telegram-token-help"
              name="bot-token"
              type="password"
              autoComplete="off"
              maxLength={128}
              required
              disabled={busy}
            />
            <Button type="submit" className="shrink-0" disabled={busy}>
              {settings.bot_username ? "Replace token" : "Connect bot"}
            </Button>
          </div>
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
              <Button size="sm" onClick={confirmChat} disabled={busy}>Confirm private chat</Button>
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
                  <input type="checkbox" className="size-4 accent-primary" checked={settings.draft_alerts}
                    onChange={(event) => savePreferences("draft_alerts", event.target.checked)} />
                  Draft-ready alerts
                </label>
                <label className="flex items-center gap-2 text-[13px]">
                  <input type="checkbox" className="size-4 accent-primary" checked={settings.reply_alerts}
                    onChange={(event) => savePreferences("reply_alerts", event.target.checked)} />
                  Reply alerts
                </label>
              </fieldset>
              <Button variant="outline" size="sm" onClick={testAlert} disabled={busy}>Send test alert</Button>
            </div>
          )}

          <div className="flex flex-wrap gap-1.5">
            {settings.status === "pairing" && (
              <Button variant="outline" size="sm" onClick={() => run(refresh)} disabled={busy}>Check for chat</Button>
            )}
            <Button variant="outline" size="sm" onClick={startPairing} disabled={busy}>
              {settings.status === "connected"
                ? "Change private chat"
                : settings.status === "unpaired" ? "Generate pairing code" : "Generate new code"}
            </Button>
            <Button variant="danger" size="sm" onClick={disconnect} disabled={busy}>Disconnect bot</Button>
          </div>
        </div>
      )}
    </Card>
  );
}
