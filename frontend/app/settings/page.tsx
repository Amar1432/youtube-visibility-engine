"use client";

import { useEffect, useState } from "react";
import { BellOff, BellRing, Monitor, Moon, Palette, Play, RefreshCw, Sun, Trash2 } from "lucide-react";
import { applyColorScheme } from "@/components/app-shell";
import { GoogleSignInCard } from "@/components/google-sign-in-card";
import { AccountEmailForm } from "@/components/account-email-form";
import { AutomationSettingsCard } from "@/components/automation-settings-card";
import { CloseAccountCard } from "@/components/close-account-card";
import { TelegramSettingsCard } from "@/components/telegram-settings-card";
import { apiFetch, PublishingSettings, TelegramSettings, User } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";
import { cn } from "@/lib/utils";

const oauthMessages = new Map([
  ["connected", "YouTube account connected."],
  ["cancelled", "Google authorization was canceled. You can try again anytime."],
  ["invalid", "This connection request expired or was already used. Start a new connection."],
  ["sign_in", "Sign in again, then start a new Google connection."],
  ["already_linked", "This YouTube channel is already connected to another workspace."],
  ["offline_required", "Google did not grant offline access. Reconnect and accept the requested permission."],
  ["failed", "Could not connect to YouTube. Check that you chose a YouTube channel and granted the requested permission."],
]);

function telegramBadgeLabel(status: TelegramSettings["status"] | null) {
  if (!status || status === "disconnected") return { label: "Telegram: Disconnected", tone: "warning" as const };
  if (status === "connected") return { label: "Telegram: Connected", tone: "success" as const };
  if (status === "unavailable") return { label: "Telegram: Unavailable", tone: "neutral" as const };
  return { label: "Telegram: Pairing", tone: "warning" as const };
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [profile, setProfile] = useState<User | null>(null);
  const [telegramStatus, setTelegramStatus] = useState<TelegramSettings["status"] | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [oauthResult, setOAuthResult] = useState<string | null>(null);

  const [scheme, setScheme] = useState<"system" | "light" | "dark">(() => {
    if (typeof window === "undefined") return "system";
    try {
      const saved = localStorage.getItem("color-scheme");
      if (saved === "light" || saved === "dark") return saved;
    } catch {
      // ignore
    }
    return "system";
  });

  async function loadSettings() {
    setLoading(true);
    try {
      const [res, user] = await Promise.all([
        apiFetch<PublishingSettings>("/api/settings"),
        apiFetch<User>("/api/auth/me"),
      ]);
      setSettings(res);
      setProfile(user);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load settings");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const location = new URL(window.location.href);
    const result = location.searchParams.get("oauth");
    if (result) {
      setOAuthResult(result);
      location.searchParams.delete("oauth");
      window.history.replaceState(window.history.state, "", location);
    }
    loadSettings();
  }, []);

  async function handleConnect() {
    setBusy(true);
    setError(null);
    setOAuthResult(null);
    try {
      const { authorization_url } = await apiFetch<{ authorization_url: string }>(
        "/api/oauth/youtube/start",
        { method: "POST" },
      );
      window.location.assign(authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start Google connection");
      setBusy(false);
    }
  }

  async function togglePublishing() {
    if (!settings) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await apiFetch<PublishingSettings>("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({
          publishing_enabled: !settings.publishing_enabled,
        }),
      });
      setSettings(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update switch");
    } finally {
      setBusy(false);
    }
  }

  async function toggleAutomation() {
    if (!settings) return;
    const current = settings.automation_enabled ?? true;
    setBusy(true);
    setError(null);
    try {
      const updated = await apiFetch<PublishingSettings>("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({
          automation_enabled: !current,
        }),
      });
      setSettings(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update alerts & drafts switch");
    } finally {
      setBusy(false);
    }
  }

  async function handleDisconnect() {
    setBusy(true);
    setError(null);
    try {
      setOAuthResult(null);
      const result = await apiFetch<{ status: string }>("/api/oauth/youtube", { method: "DELETE" });
      await loadSettings();
      if (result.status === "disconnected_revoke_failed") {
        setError("YouTube was disconnected here. To remove access in Google, review your Google Account connections.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to disconnect");
    } finally {
      setBusy(false);
    }
  }

  function selectScheme(next: "system" | "light" | "dark") {
    setScheme(next);
    applyColorScheme(next);
  }

  const usedCount = settings?.daily_used_count ?? 0;
  const dailyLimit = settings?.daily_publish_limit ?? 20;
  const usagePct = dailyLimit > 0 ? Math.min(100, Math.round((usedCount / dailyLimit) * 100)) : 0;
  const tgPill = telegramBadgeLabel(telegramStatus);

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Settings</h1>
          <p className="text-[13px] text-muted">
            Configure YouTube publishing, notification alerts, automation rules, and account preferences.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {settings && (
            <Badge tone={(settings.automation_enabled ?? true) ? "success" : "warning"}>
              {(settings.automation_enabled ?? true)
                ? "Alerts & Drafts: Active"
                : "Alerts & Drafts: Paused"}
            </Badge>
          )}
          <Badge tone={settings?.connected ? "success" : "neutral"}>
            {loading
              ? "YouTube: Loading..."
              : settings?.connected
                ? "YouTube: Connected"
                : "YouTube: Disconnected"}
          </Badge>
          {profile?.workspace_id != null && (
            <Badge tone={tgPill.tone}>{tgPill.label}</Badge>
          )}
          {settings && (
            <Badge tone="neutral">
              Daily Limit: {usedCount}/{dailyLimit} posts used
            </Badge>
          )}
        </div>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {settings && (
        <Card id="automation-master-switch" className="p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface-muted text-muted">
                {(settings.automation_enabled ?? true) ? (
                  <BellRing className="h-3.5 w-3.5" />
                ) : (
                  <BellOff className="h-3.5 w-3.5" />
                )}
              </span>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold">
                    Alerts, Notifications &amp; Draft Generation
                  </h2>
                  <Badge tone={(settings.automation_enabled ?? true) ? "success" : "warning"}>
                    <span
                      className={cn(
                        "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                        (settings.automation_enabled ?? true) ? "bg-emerald-500" : "bg-amber-500",
                      )}
                    />
                    {(settings.automation_enabled ?? true) ? "Active" : "Paused"}
                  </Badge>
                </div>
                <p className="mt-0.5 text-xs text-muted">
                  {(settings.automation_enabled ?? true)
                    ? "Running normally. Turn off to stop all Telegram alerts, reply notifications, polling, auto-actions, and draft generation for your account."
                    : "All alerts, Telegram notifications, background reply polling, auto-actions, and draft generation are paused for your account."}
                </p>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-2.5">
              <button
                type="button"
                role="switch"
                aria-checked={settings.automation_enabled ?? true}
                aria-label="Toggle all alerts, notifications, and draft generation"
                disabled={busy}
                onClick={toggleAutomation}
                className={cn(
                  "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50",
                  (settings.automation_enabled ?? true)
                    ? "bg-emerald-600"
                    : "border-border bg-surface-muted",
                )}
              >
                <span
                  className={cn(
                    "pointer-events-none inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform",
                    (settings.automation_enabled ?? true) ? "translate-x-4" : "translate-x-0.5",
                  )}
                />
              </button>
              <span className="text-xs font-medium">
                {(settings.automation_enabled ?? true) ? "Enabled" : "Stopped"}
              </span>
            </div>
          </div>
        </Card>
      )}

      <Card id="youtube-publishing" className="p-4 space-y-4">
        {oauthResult && oauthMessages.has(oauthResult) && (
          <p
            role="status"
            className={
              oauthResult === "connected"
                ? "text-[13px] text-emerald-700 dark:text-emerald-300"
                : "text-[13px] text-red-600 dark:text-red-400"
            }
          >
            {oauthMessages.get(oauthResult)}
          </p>
        )}

        <div className="flex items-start gap-3">
          <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface-muted text-muted">
            <Play className="h-3.5 w-3.5" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold">YouTube Publishing Account</h2>
              <Badge tone={settings?.connected ? "success" : "neutral"}>
                <span
                  className={cn(
                    "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                    settings?.connected ? "bg-emerald-500" : "bg-zinc-400",
                  )}
                />
                {loading ? "Loading..." : settings?.connected ? "Connected" : "Disconnected"}
              </Badge>
            </div>
            <p className="mt-0.5 text-xs text-muted">
              {settings?.connected
                ? `Connected as ${settings.posting_channel_name} (${settings.posting_channel_id})`
                : "Monitoring and draft review work without OAuth. Publishing starts disabled."}
            </p>
          </div>
        </div>

        {settings?.connected ? (
          <div className="space-y-3 border-t border-border pt-3.5">
            <div className="flex flex-col gap-2 rounded-md border border-border bg-surface-muted/40 px-3 py-2.5 sm:flex-row sm:items-center sm:gap-4">
              <p className="shrink-0 text-xs font-medium text-muted">
                Daily capacity used today (Asia/Kolkata)
              </p>
              <div
                className="h-2 min-w-[120px] flex-1 overflow-hidden rounded-full bg-surface-muted"
                aria-hidden="true"
              >
                <div
                  className="h-full rounded-full bg-emerald-500 transition-all"
                  style={{ width: `${usagePct}%` }}
                />
              </div>
              <span className="shrink-0 font-mono text-xs tabular-nums text-muted">
                {usedCount} of {dailyLimit} published ({usagePct}%)
              </span>
            </div>

            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-xs text-muted">
                <span className="font-medium text-foreground">Publishing switch</span>
                {" — Only approved comments are published when enabled"}
              </p>
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.publishing_enabled}
                  aria-label="Toggle YouTube publishing"
                  disabled={busy}
                  onClick={togglePublishing}
                  className={cn(
                    "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50",
                    settings.publishing_enabled ? "bg-emerald-600" : "bg-surface-muted border-border",
                  )}
                >
                  <span
                    className={cn(
                      "pointer-events-none inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform",
                      settings.publishing_enabled ? "translate-x-4" : "translate-x-0.5",
                    )}
                  />
                </button>
                <span className="text-xs font-medium">
                  {settings.publishing_enabled ? "Publishing Enabled" : "Publishing Disabled"}
                </span>
              </div>
            </div>

            <div className="flex flex-wrap gap-2 pt-1">
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={handleConnect}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Reconnect YouTube
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                className="border-red-500/35 text-red-600 hover:bg-red-500/10 dark:text-red-400"
                onClick={handleDisconnect}
              >
                <Trash2 className="h-3.5 w-3.5" />
                Disconnect &amp; Cancel Pending
              </Button>
            </div>
          </div>
        ) : (
          <div className="border-t border-border pt-3.5">
            <Button
              disabled={busy || loading || !profile}
              onClick={handleConnect}
            >
              Connect YouTube Account
            </Button>
          </div>
        )}
      </Card>

      {profile?.workspace_id != null && (
        <TelegramSettingsCard onStatusChange={setTelegramStatus} />
      )}

      {profile?.can_enroll_email && (
        <Card id="account-email" className="space-y-3 p-4">
          <div>
            <h2 className="text-sm font-semibold">Account email</h2>
            <p className="text-[13px] text-muted">
              Verify an email address to enable email sign-in and password recovery.
            </p>
          </div>
          <AccountEmailForm purpose="enroll" />
        </Card>
      )}

      <GoogleSignInCard />

      <AutomationSettingsCard
        initialSettings={settings}
        onUpdated={(updated) => setSettings(updated)}
      />

      <Card className="p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-3">
            <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface-muted text-muted">
              <Palette className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-semibold">Appearance</h2>
              <p className="text-xs text-muted">
                Choose system preference or pin light/dark mode.
              </p>
            </div>
          </div>

          <div className="inline-flex w-fit shrink-0 items-center gap-1 rounded-lg border border-border bg-surface-muted/60 p-1">
            {(
              [
                { value: "system", label: "System", icon: Monitor },
                { value: "light", label: "Light", icon: Sun },
                { value: "dark", label: "Dark", icon: Moon },
              ] as const
            ).map(({ value, label, icon: Icon }) => (
              <Button
                key={value}
                type="button"
                size="sm"
                variant={scheme === value ? "primary" : "ghost"}
                onClick={() => selectScheme(value)}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </Button>
            ))}
          </div>
        </div>
      </Card>

      <CloseAccountCard />
    </div>
  );
}
