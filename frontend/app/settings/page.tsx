"use client";

import { useEffect, useState } from "react";
import { applyColorScheme } from "@/components/app-shell";
import { AccountEmailForm } from "@/components/account-email-form";
import { AutomationSettingsCard } from "@/components/automation-settings-card";
import { CloseAccountCard } from "@/components/close-account-card";
import { TelegramSettingsCard } from "@/components/telegram-settings-card";
import { apiFetch, PublishingSettings, User } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";

const oauthMessages = new Map([
  ["connected", "YouTube account connected."],
  ["cancelled", "Google authorization was canceled. You can try again anytime."],
  ["invalid", "This connection request expired or was already used. Start a new connection."],
  ["sign_in", "Sign in again, then start a new Google connection."],
  ["already_linked", "This YouTube channel is already connected to another workspace."],
  ["offline_required", "Google did not grant offline access. Reconnect and accept the requested permission."],
  ["failed", "Could not connect to YouTube. Check that you chose a YouTube channel and granted the requested permission."],
]);

export default function SettingsPage() {
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [profile, setProfile] = useState<User | null>(null);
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

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
        <p className="text-[13px] text-muted">
          YouTube publishing connection and appearance preferences.
        </p>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      <Card id="youtube-publishing" className="p-4 space-y-3.5">
        {oauthResult && oauthMessages.has(oauthResult) && (
          <p
            role="status"
            className={oauthResult === "connected" ? "text-[13px] text-muted" : "text-[13px] text-red-600 dark:text-red-400"}
          >
            {oauthMessages.get(oauthResult)}
          </p>
        )}
        <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold">YouTube Publishing Account</h2>
            <p className="text-[13px] text-muted">
              {settings?.connected
                ? `Connected as ${settings.posting_channel_name} (${settings.posting_channel_id})`
                : "Monitoring and draft review work without OAuth. Publishing starts disabled."}
            </p>
          </div>
          <Badge tone={settings?.connected ? "success" : "neutral"}>
            {loading ? "Loading..." : settings?.connected ? "Connected" : "Disconnected"}
          </Badge>
        </div>

        {settings?.connected ? (
          <div className="space-y-3.5 border-t border-border pt-3.5">
            <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <p className="text-[13px] font-medium">Publishing switch</p>
                <p className="text-xs text-muted">
                  Daily capacity used today (Asia/Kolkata):{" "}
                  {settings.daily_used_count} / {settings.daily_publish_limit}
                </p>
              </div>
              <Button
                size="sm"
                variant={settings.publishing_enabled ? "primary" : "outline"}
                disabled={busy}
                onClick={togglePublishing}
              >
                {settings.publishing_enabled
                  ? "Publishing Enabled (Click to Disable)"
                  : "Publishing Disabled (Click to Enable)"}
              </Button>
            </div>

            <div className="flex flex-wrap gap-1.5">
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={handleConnect}
              >
                Reconnect YouTube
              </Button>
              <Button
                variant="danger"
                size="sm"
                disabled={busy}
                onClick={handleDisconnect}
              >
                Disconnect & Cancel Pending
              </Button>
            </div>
          </div>
        ) : (
          <div>
            <Button
              disabled={busy || loading || !profile}
              onClick={handleConnect}
            >
              Connect YouTube Account
            </Button>
          </div>
        )}
      </Card>

      {profile?.workspace_id != null && <TelegramSettingsCard />}

      {profile?.can_enroll_email && (
        <Card id="account-email" className="space-y-3 p-4">
          <div>
            <h2 className="text-sm font-semibold">Account email</h2>
            <p className="text-[13px] text-muted">Verify an email address to enable email sign-in and password recovery.</p>
          </div>
          <AccountEmailForm purpose="enroll" />
        </Card>
      )}

      <AutomationSettingsCard
        initialSettings={settings}
        onUpdated={(updated) => setSettings(updated)}
      />

      <Card className="p-4 space-y-3">
        <div>
          <h2 className="text-sm font-semibold">Appearance</h2>
          <p className="text-[13px] text-muted">
            Choose system preference or pin light/dark mode.
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {(["system", "light", "dark"] as const).map((option) => (
            <Button
              key={option}
              size="sm"
              variant={scheme === option ? "primary" : "outline"}
              onClick={() => selectScheme(option)}
            >
              {option.charAt(0).toUpperCase() + option.slice(1)}
            </Button>
          ))}
        </div>
      </Card>

      <CloseAccountCard />
    </div>
  );
}
