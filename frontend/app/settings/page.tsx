"use client";

import { useEffect, useState } from "react";
import { applyColorScheme } from "@/components/app-shell";
import { AutomationSettingsCard } from "@/components/automation-settings-card";
import { apiFetch, PublishingSettings } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui";

export default function SettingsPage() {
  const [settings, setSettings] = useState<PublishingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
      const res = await apiFetch<PublishingSettings>("/api/settings");
      setSettings(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load settings");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadSettings();
  }, []);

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
      await apiFetch("/api/oauth/youtube", { method: "DELETE" });
      await loadSettings();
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
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
        <p className="text-sm text-muted">
          YouTube publishing connection and appearance preferences.
        </p>
      </div>

      {error && (
        <Card className="border-red-500/40 p-4 text-sm text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      <Card className="p-5 space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="font-semibold">YouTube Publishing Account</h2>
            <p className="text-sm text-muted">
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
          <div className="space-y-4 border-t border-border pt-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <p className="text-sm font-medium">Publishing switch</p>
                <p className="text-xs text-muted">
                  Daily capacity used today (Asia/Kolkata):{" "}
                  {settings.daily_used_count} / {settings.daily_publish_limit}
                </p>
              </div>
              <Button
                variant={settings.publishing_enabled ? "primary" : "outline"}
                disabled={busy}
                onClick={togglePublishing}
              >
                {settings.publishing_enabled
                  ? "Publishing Enabled (Click to Disable)"
                  : "Publishing Disabled (Click to Enable)"}
              </Button>
            </div>

            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => {
                  window.location.href = "/api/oauth/youtube/start";
                }}
              >
                Reconnect YouTube
              </Button>
              <Button
                variant="danger"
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
              disabled={loading}
              onClick={() => {
                window.location.href = "/api/oauth/youtube/start";
              }}
            >
              Connect YouTube Account
            </Button>
          </div>
        )}
      </Card>

      <AutomationSettingsCard
        initialSettings={settings}
        onUpdated={(updated) => setSettings(updated)}
      />

      <Card className="p-5 space-y-3">
        <h2 className="font-semibold">Appearance</h2>
        <p className="text-sm text-muted">
          Choose system preference or pin light/dark mode.
        </p>
        <div className="flex flex-wrap gap-2">
          {(["system", "light", "dark"] as const).map((option) => (
            <Button
              key={option}
              variant={scheme === option ? "primary" : "outline"}
              onClick={() => selectScheme(option)}
            >
              {option.charAt(0).toUpperCase() + option.slice(1)}
            </Button>
          ))}
        </div>
      </Card>
    </div>
  );
}
