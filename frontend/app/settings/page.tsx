"use client";

import { useEffect, useState } from "react";
import {
  BellOff,
  BellRing,
  Network,
  Palette,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Unlink,
  UserCog,
} from "lucide-react";
import { applyColorScheme } from "@/components/app-shell";
import { GoogleSignInCard } from "@/components/google-sign-in-card";
import { AccountEmailForm } from "@/components/account-email-form";
import { AutomationSettingsCard } from "@/components/automation-settings-card";
import { CloseAccountCard } from "@/components/close-account-card";
import { TelegramSettingsCard } from "@/components/telegram-settings-card";
import { useToast } from "@/components/toast-provider";
import { apiFetch, PublishingSettings, TelegramSettings, User } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";
import { cn } from "@/lib/utils";

type SettingsTab = "connections" | "automation" | "account";

const HASH_TAB_MAP: Record<string, SettingsTab> = {
  "#automation-master-switch": "connections",
  "#youtube-publishing": "connections",
  "#telegram-alerts": "connections",
  "#automation": "automation",
  "#account-email": "account",
  "#close-account": "account",
};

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
  const toast = useToast();
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [profile, setProfile] = useState<User | null>(null);
  const [telegramStatus, setTelegramStatus] = useState<TelegramSettings["status"] | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [oauthResult, setOAuthResult] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<SettingsTab>("connections");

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
    const hashTab = HASH_TAB_MAP[window.location.hash];
    if (hashTab) {
      setActiveTab(hashTab);
    }
    loadSettings();
  }, []);

  async function handleConnect() {
    setBusy(true);
    setError(null);
    setOAuthResult(null);
    try {
      const { authorization_url } = await toast.track(
        apiFetch<{ authorization_url: string }>("/api/oauth/youtube/start", {
          method: "POST",
        }),
        {
          pending: "Starting Google authorization...",
          success: "Redirecting to Google...",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to start Google connection",
        },
      );
      window.location.assign(authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start Google connection");
      setBusy(false);
    }
  }

  async function togglePublishing() {
    if (!settings) return;
    const nextEnabled = !settings.publishing_enabled;
    setBusy(true);
    setError(null);
    try {
      const updated = await toast.track(
        apiFetch<PublishingSettings>("/api/settings", {
          method: "PATCH",
          body: JSON.stringify({
            publishing_enabled: nextEnabled,
          }),
        }),
        {
          pending: nextEnabled ? "Enabling YouTube publishing..." : "Disabling YouTube publishing...",
          success: nextEnabled ? "YouTube publishing enabled." : "YouTube publishing disabled.",
          error: (err) => (err instanceof Error ? err.message : "Failed to update switch"),
        },
      );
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
    const nextEnabled = !current;
    setBusy(true);
    setError(null);
    try {
      const updated = await toast.track(
        apiFetch<PublishingSettings>("/api/settings", {
          method: "PATCH",
          body: JSON.stringify({
            automation_enabled: nextEnabled,
          }),
        }),
        {
          pending: nextEnabled ? "Resuming automation..." : "Pausing automation...",
          success: nextEnabled ? "Automation resumed." : "Automation paused.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to update alerts & drafts switch",
        },
      );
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
      const result = await toast.track(
        apiFetch<{ status: string }>("/api/oauth/youtube", { method: "DELETE" }),
        {
          pending: "Disconnecting YouTube account...",
          success: "YouTube publishing account disconnected.",
          error: (err) => (err instanceof Error ? err.message : "Failed to disconnect"),
        },
      );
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
  const automationEnabled = settings?.automation_enabled ?? true;

  const tabs: Array<{
    id: SettingsTab;
    label: string;
    icon: typeof Network;
  }> = [
    { id: "connections", label: "Connections & Alerts", icon: Network },
    { id: "automation", label: "Automation & Prompts", icon: SlidersHorizontal },
    { id: "account", label: "Account & Appearance", icon: UserCog },
  ];

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <header className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Settings</h1>
          <p className="mt-0.5 text-[13px] text-muted">
            Configure YouTube publishing, notification alerts, automation rules, and account preferences.
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {settings && (
            <Badge
              tone={automationEnabled ? "success" : "warning"}
              className="rounded-full px-2.5 py-0.5 text-xs"
            >
              <span
                className={cn(
                  "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                  automationEnabled ? "bg-emerald-500" : "bg-amber-500",
                )}
              />
              {automationEnabled ? "Alerts & Drafts: Active" : "Alerts & Drafts: Paused"}
            </Badge>
          )}
          <Badge
            tone={settings?.connected ? "success" : "neutral"}
            className="rounded-full px-2.5 py-0.5 text-xs"
          >
            {loading
              ? "YouTube: Loading..."
              : settings?.connected
                ? "YouTube: Connected"
                : "YouTube: Disconnected"}
          </Badge>
          {profile?.workspace_id != null && (
            <Badge tone={tgPill.tone} className="rounded-full px-2.5 py-0.5 text-xs">
              {tgPill.label}
            </Badge>
          )}
          {settings && (
            <Badge tone="neutral" className="rounded-full px-2.5 py-0.5 font-mono text-xs tabular-nums">
              Daily Limit: {usedCount}/{dailyLimit} posts used
            </Badge>
          )}
        </div>
      </header>

      <div className="border-b border-border">
        <nav
          role="tablist"
          aria-label="Settings categories"
          className="flex flex-wrap items-center gap-1.5 pb-2.5"
        >
          {tabs.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                id={`tab-${id}`}
                aria-selected={active}
                aria-controls={`panel-${id}`}
                onClick={() => setActiveTab(id)}
                className={cn(
                  "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-3 text-xs font-medium whitespace-nowrap transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
                  active
                    ? "bg-primary text-primary-foreground shadow-xs"
                    : "text-muted hover:bg-surface-muted hover:text-foreground",
                )}
              >
                <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      {/* TAB PANEL 1: Connections & Alerts */}
      <div
        id="panel-connections"
        role="tabpanel"
        aria-labelledby="tab-connections"
        className={activeTab === "connections" ? "flex flex-col gap-4" : "hidden"}
      >
        {settings && (
          <Card id="automation-master-switch" className="px-4 py-3">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex min-w-0 items-start gap-2.5">
                <span className="mt-0.5 inline-flex shrink-0 items-center justify-center text-muted" aria-hidden="true">
                  {automationEnabled ? (
                    <BellRing className="h-4 w-4" />
                  ) : (
                    <BellOff className="h-4 w-4" />
                  )}
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-semibold">
                      Alerts, Notifications &amp; Draft Generation
                    </h2>
                    <Badge
                      tone={automationEnabled ? "success" : "warning"}
                      className="rounded-full px-2 py-0.5"
                    >
                      <span
                        className={cn(
                          "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                          automationEnabled ? "bg-emerald-500" : "bg-amber-500",
                        )}
                      />
                      {automationEnabled ? "Active" : "Paused"}
                    </Badge>
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    {automationEnabled
                      ? "Running normally. Turn off to stop all Telegram alerts, reply notifications, polling, auto-actions, and draft generation."
                      : "All alerts, Telegram notifications, background reply polling, auto-actions, and draft generation are paused for your account."}
                  </p>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-2.5">
                <button
                  type="button"
                  role="switch"
                  aria-checked={automationEnabled}
                  aria-label="Toggle all alerts, notifications, and draft generation"
                  disabled={busy}
                  onClick={toggleAutomation}
                  className={cn(
                    "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50",
                    automationEnabled ? "bg-emerald-600" : "border-border bg-surface-muted",
                  )}
                >
                  <span
                    className={cn(
                      "pointer-events-none inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform",
                      automationEnabled ? "translate-x-4" : "translate-x-0.5",
                    )}
                  />
                </button>
                <span className="text-xs font-medium whitespace-nowrap">
                  {automationEnabled ? "Enabled" : "Paused"}
                </span>
              </div>
            </div>
          </Card>
        )}

        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
          {/* Left Column: YouTube Publishing (+ Google Sign-In when Telegram Alerts fills Right Column) */}
          <div className="flex min-w-0 flex-col gap-4">
            <Card id="youtube-publishing" className="space-y-4 p-4">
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

              <div className="space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="inline-flex shrink-0 items-center justify-center text-red-500" aria-hidden="true">
                      <Play className="h-4 w-4 fill-current" />
                    </span>
                    <h2 className="truncate text-[15px] font-semibold">YouTube Publishing Account</h2>
                  </div>
                  <Badge
                    tone={settings?.connected ? "success" : "neutral"}
                    className="rounded-full px-2.5 py-0.5"
                  >
                    <span
                      className={cn(
                        "mr-1.5 inline-block h-1.5 w-1.5 rounded-full",
                        settings?.connected ? "bg-emerald-500" : "bg-zinc-400",
                      )}
                    />
                    {loading ? "Loading..." : settings?.connected ? "Connected" : "Disconnected"}
                  </Badge>
                </div>
                <p className="text-xs text-muted">
                  {settings?.connected ? (
                    <>
                      Connected as{" "}
                      <span className="font-medium text-foreground">
                        {settings.posting_channel_name}
                      </span>{" "}
                      <span className="font-mono text-muted">({settings.posting_channel_id})</span>
                    </>
                  ) : (
                    "Monitoring and draft review work without OAuth. Publishing starts disabled."
                  )}
                </p>
              </div>

              {settings?.connected ? (
                <div className="space-y-3">
                  <div className="flex flex-col gap-2 rounded-md border border-border bg-surface-muted/40 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-xs text-muted">
                        Daily capacity used today (Asia/Kolkata)
                      </p>
                      <span className="shrink-0 font-mono text-xs tabular-nums text-foreground">
                        {usedCount} of {dailyLimit} ({usagePct}%)
                      </span>
                    </div>
                    <div
                      className="h-1.5 w-full overflow-hidden rounded-full bg-surface-muted"
                      role="progressbar"
                      aria-valuenow={usedCount}
                      aria-valuemin={0}
                      aria-valuemax={dailyLimit}
                      aria-label="Daily YouTube publishing capacity used"
                    >
                      <div
                        className="h-full rounded-full bg-emerald-500 transition-all"
                        style={{ width: `${usagePct}%` }}
                      />
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-3 rounded-md border border-border bg-surface-muted/40 p-3">
                    <div className="min-w-0">
                      <p className="text-[13px] font-medium text-foreground">Publishing switch</p>
                      <p className="text-xs text-muted">
                        Only approved comments are published when enabled
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        role="switch"
                        aria-checked={settings.publishing_enabled}
                        aria-label="Toggle YouTube publishing"
                        disabled={busy}
                        onClick={togglePublishing}
                        className={cn(
                          "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50",
                          settings.publishing_enabled
                            ? "bg-emerald-600"
                            : "border-border bg-surface-muted",
                        )}
                      >
                        <span
                          className={cn(
                            "pointer-events-none inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform",
                            settings.publishing_enabled ? "translate-x-4" : "translate-x-0.5",
                          )}
                        />
                      </button>
                      <span
                        className={cn(
                          "text-xs font-medium whitespace-nowrap",
                          settings.publishing_enabled
                            ? "text-emerald-700 dark:text-emerald-300"
                            : "text-muted",
                        )}
                      >
                        {settings.publishing_enabled ? "Enabled" : "Paused"}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                    <Button
                      variant="outline"
                      size="sm"
                      loading={busy}
                      onClick={handleConnect}
                    >
                      {!busy && <RefreshCw className="h-3.5 w-3.5" />}
                      Reconnect YouTube
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      loading={busy}
                      className="border-red-500/40 bg-red-500/10 text-red-700 hover:bg-red-500/20 dark:text-red-300"
                      onClick={handleDisconnect}
                    >
                      {!busy && <Unlink className="h-3.5 w-3.5" />}
                      Disconnect &amp; Cancel Pending
                    </Button>
                  </div>
                </div>
              ) : (
                <div className="border-t border-border pt-3">
                  <Button
                    loading={busy}
                    disabled={loading || !profile}
                    onClick={handleConnect}
                  >
                    {busy ? "Connecting..." : "Connect YouTube Account"}
                  </Button>
                </div>
              )}
            </Card>

            {profile?.workspace_id != null && <GoogleSignInCard />}
          </div>

          {/* Right Column: Telegram Alerts (or Google Sign-In in Legacy Scope) */}
          <div className="min-w-0">
            {profile?.workspace_id != null ? (
              <TelegramSettingsCard onStatusChange={setTelegramStatus} />
            ) : (
              <GoogleSignInCard />
            )}
          </div>
        </div>
      </div>

      {/* TAB PANEL 2: Automation & Prompts */}
      <div
        id="panel-automation"
        role="tabpanel"
        aria-labelledby="tab-automation"
        className={activeTab === "automation" ? "flex flex-col gap-4" : "hidden"}
      >
        <AutomationSettingsCard
          initialSettings={settings}
          onUpdated={(updated) => setSettings(updated)}
        />
      </div>

      {/* TAB PANEL 3: Account & Appearance */}
      <div
        id="panel-account"
        role="tabpanel"
        aria-labelledby="tab-account"
        className={activeTab === "account" ? "flex flex-col gap-4" : "hidden"}
      >
        <Card className="p-4">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0 space-y-1">
              <div className="flex items-center gap-2">
                <Palette className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                <h2 className="text-[15px] font-semibold">Appearance</h2>
              </div>
              <p className="text-xs text-muted">
                Choose system preference or pin light/dark mode.
              </p>
            </div>

            <div
              role="group"
              aria-label="Theme preference"
              className="inline-flex h-8 w-fit shrink-0 items-center rounded-md border border-border bg-surface-muted/60 p-0.5"
            >
              {(
                [
                  { value: "system", label: "System" },
                  { value: "light", label: "Light" },
                  { value: "dark", label: "Dark" },
                ] as const
              ).map(({ value, label }) => {
                const selected = scheme === value;
                return (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => selectScheme(value)}
                    className={cn(
                      "inline-flex h-7 cursor-pointer items-center justify-center rounded-sm px-3 text-xs font-medium whitespace-nowrap transition-colors",
                      selected
                        ? "bg-primary text-primary-foreground shadow-xs"
                        : "text-muted hover:text-foreground",
                    )}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>
        </Card>

        {profile?.can_enroll_email && (
          <Card id="account-email" className="space-y-3 p-4">
            <div>
              <h2 className="text-[15px] font-semibold">Account email</h2>
              <p className="text-xs text-muted">
                Verify an email address to enable email sign-in and password recovery.
              </p>
            </div>
            <AccountEmailForm purpose="enroll" />
          </Card>
        )}

        <CloseAccountCard />
      </div>
    </div>
  );
}
