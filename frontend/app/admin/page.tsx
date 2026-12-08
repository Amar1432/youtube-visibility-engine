"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { AdminUserCard } from "@/components/admin-user-card";
import { Badge, Button, Card, Input, Label } from "@/components/ui";
import {
  AdminPlatformLimits,
  AdminUserCreatedResponse,
  AdminUserItem,
  apiFetch,
  User,
} from "@/lib/api";

interface GeneratedSecretBanner {
  identity: string;
  password: string;
}

export default function AdminPage() {
  const [me, setMe] = useState<User | null>(null);
  const [limits, setLimits] = useState<AdminPlatformLimits | null>(null);
  const [users, setUsers] = useState<AdminUserItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [savingLimits, setSavingLimits] = useState(false);
  const [creatingUser, setCreatingUser] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [secretBanner, setSecretBanner] = useState<GeneratedSecretBanner | null>(null);

  const [registrationEnabled, setRegistrationEnabled] = useState(false);
  const [maxAccounts, setMaxAccounts] = useState("50");
  const [maxChannels, setMaxChannels] = useState("200");
  const [defaultFollowLimit, setDefaultFollowLimit] = useState("20");
  const [defaultGenLimit, setDefaultGenLimit] = useState("30");
  const [globalGenLimit, setGlobalGenLimit] = useState("250");
  const [defaultPublishLimit, setDefaultPublishLimit] = useState("20");
  const [globalPublishLimit, setGlobalPublishLimit] = useState("100");

  const [newEmail, setNewEmail] = useState("");
  const [generatePassword, setGeneratePassword] = useState(true);
  const [newPassword, setNewPassword] = useState("");

  function syncLimitsForm(next: AdminPlatformLimits) {
    setLimits(next);
    setRegistrationEnabled(next.registration_enabled);
    setMaxAccounts(String(next.max_active_accounts));
    setMaxChannels(String(next.max_monitored_channels));
    setDefaultFollowLimit(String(next.workspace_follow_limit));
    setDefaultGenLimit(String(next.workspace_daily_generation_limit));
    setGlobalGenLimit(String(next.global_daily_generation_limit));
    setDefaultPublishLimit(String(next.daily_publish_limit));
    setGlobalPublishLimit(String(next.global_daily_publish_limit));
  }

  const loadAdminData = useCallback(async () => {
    setLoading(true);
    try {
      const currentUser = await apiFetch<User>("/api/auth/me");
      setMe(currentUser);
      if (!currentUser.is_superadmin) {
        setLoading(false);
        return;
      }
      const [limitsResp, usersResp] = await Promise.all([
        apiFetch<AdminPlatformLimits>("/api/admin/limits"),
        apiFetch<AdminUserItem[]>("/api/admin/users"),
      ]);
      syncLimitsForm(limitsResp);
      setUsers(usersResp);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load admin console");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAdminData();
  }, [loadAdminData]);

  async function saveGlobalLimits(event: FormEvent) {
    event.preventDefault();
    setSavingLimits(true);
    setError("");
    setNotice("");
    try {
      const updated = await apiFetch<AdminPlatformLimits>("/api/admin/limits", {
        method: "PATCH",
        body: JSON.stringify({
          registration_enabled: registrationEnabled,
          max_active_accounts: Number.parseInt(maxAccounts, 10),
          max_monitored_channels: Number.parseInt(maxChannels, 10),
          workspace_follow_limit: Number.parseInt(defaultFollowLimit, 10),
          workspace_daily_generation_limit: Number.parseInt(defaultGenLimit, 10),
          global_daily_generation_limit: Number.parseInt(globalGenLimit, 10),
          daily_publish_limit: Number.parseInt(defaultPublishLimit, 10),
          global_daily_publish_limit: Number.parseInt(globalPublishLimit, 10),
        }),
      });
      syncLimitsForm(updated);
      const refreshedUsers = await apiFetch<AdminUserItem[]>("/api/admin/users");
      setUsers(refreshedUsers);
      setNotice("Saved global platform limits.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save global limits");
    } finally {
      setSavingLimits(false);
    }
  }

  async function createUser(event: FormEvent) {
    event.preventDefault();
    setCreatingUser(true);
    setError("");
    setNotice("");
    try {
      const body = generatePassword
        ? { email: newEmail, generate_password: true }
        : { email: newEmail, password: newPassword, generate_password: false };
      const created = await apiFetch<AdminUserCreatedResponse>("/api/admin/users", {
        method: "POST",
        body: JSON.stringify(body),
      });
      setUsers((prev) => [...prev, created.user]);
      setNewEmail("");
      setNewPassword("");
      if (created.generated_password) {
        setSecretBanner({
          identity: created.user.email || `User #${created.user.id}`,
          password: created.generated_password,
        });
      } else {
        setNotice(`Created user ${created.user.email}.`);
      }
      const updatedLimits = await apiFetch<AdminPlatformLimits>("/api/admin/limits");
      syncLimitsForm(updatedLimits);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create user");
    } finally {
      setCreatingUser(false);
    }
  }

  async function copySecret() {
    if (!secretBanner) return;
    try {
      await navigator.clipboard.writeText(
        `Email: ${secretBanner.identity}\nPassword: ${secretBanner.password}`,
      );
      setNotice("Copied credentials to clipboard.");
    } catch {
      setError("Could not copy automatically. Copy the password manually before dismissing.");
    }
  }

  if (loading) {
    return <p className="text-[13px] text-muted">Loading admin console...</p>;
  }

  if (!me?.is_superadmin) {
    return (
      <Card className="p-5">
        <h1 className="text-base font-semibold">Superadmin access required</h1>
        <p className="mt-1 text-[13px] text-muted">
          Only the platform superadmin account can manage global defaults, workspace limits, and users.
        </p>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Superadmin</h1>
        <p className="text-[13px] text-muted">
          Manage default platform limits, per-workspace overrides, and user accounts. Private user drafts, OAuth tokens, and Telegram credentials remain isolated.
        </p>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}
      {notice && (
        <Card className="border-emerald-500/40 p-3.5 text-[13px] text-emerald-700 dark:text-emerald-300">
          {notice}
        </Card>
      )}
      {secretBanner && (
        <Card className="border-amber-500/50 bg-amber-500/5 p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <p className="text-xs font-semibold text-amber-800 dark:text-amber-300">
                One-time generated password for {secretBanner.identity}
              </p>
              <p className="font-mono text-sm font-semibold select-all">
                {secretBanner.password}
              </p>
              <p className="text-xs text-muted">
                Copy and share this password now. It is not stored in plaintext and cannot be viewed again.
              </p>
            </div>
            <div className="flex shrink-0 gap-2">
              <Button type="button" size="sm" onClick={copySecret}>
                Copy credentials
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setSecretBanner(null)}
              >
                Dismiss
              </Button>
            </div>
          </div>
        </Card>
      )}

      {limits && (
        <Card className="p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">Global defaults & capacity</h2>
            <div className="flex flex-wrap gap-2">
              <Badge>
                Accounts: {limits.active_accounts_count} / {limits.max_active_accounts}
              </Badge>
              <Badge>
                Channels: {limits.monitored_channels_count} / {limits.max_monitored_channels}
              </Badge>
              <Badge>
                Generations today: {limits.global_generation_used_today} / {limits.global_daily_generation_limit}
              </Badge>
              <Badge>
                Publishes today: {limits.global_publish_used_today} / {limits.global_daily_publish_limit}
              </Badge>
            </div>
          </div>

          <form onSubmit={saveGlobalLimits} className="space-y-4">
            <label className="flex items-center gap-2 text-[13px] font-medium">
              <input
                type="checkbox"
                checked={registrationEnabled}
                onChange={(e) => setRegistrationEnabled(e.target.checked)}
                disabled={savingLimits}
                className="h-4 w-4 rounded border-border"
              />
              Allow public self-service registration
            </label>

            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <Label htmlFor="global-follow-limit">Default follow limit</Label>
                <Input
                  id="global-follow-limit"
                  type="number"
                  min={1}
                  max={10000}
                  value={defaultFollowLimit}
                  onChange={(e) => setDefaultFollowLimit(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
              <div>
                <Label htmlFor="global-ws-gen-limit">Default daily generations</Label>
                <Input
                  id="global-ws-gen-limit"
                  type="number"
                  min={1}
                  max={100000}
                  value={defaultGenLimit}
                  onChange={(e) => setDefaultGenLimit(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
              <div>
                <Label htmlFor="global-ws-pub-limit">Default daily publishes</Label>
                <Input
                  id="global-ws-pub-limit"
                  type="number"
                  min={1}
                  max={10000}
                  value={defaultPublishLimit}
                  onChange={(e) => setDefaultPublishLimit(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
              <div>
                <Label htmlFor="global-max-accounts">Max active accounts</Label>
                <Input
                  id="global-max-accounts"
                  type="number"
                  min={1}
                  max={100000}
                  value={maxAccounts}
                  onChange={(e) => setMaxAccounts(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
              <div>
                <Label htmlFor="global-max-channels">Max monitored channels</Label>
                <Input
                  id="global-max-channels"
                  type="number"
                  min={1}
                  max={100000}
                  value={maxChannels}
                  onChange={(e) => setMaxChannels(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
              <div>
                <Label htmlFor="global-gen-cap">Global daily generations</Label>
                <Input
                  id="global-gen-cap"
                  type="number"
                  min={1}
                  max={1000000}
                  value={globalGenLimit}
                  onChange={(e) => setGlobalGenLimit(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
              <div>
                <Label htmlFor="global-pub-cap">Global daily publishes</Label>
                <Input
                  id="global-pub-cap"
                  type="number"
                  min={1}
                  max={1000000}
                  value={globalPublishLimit}
                  onChange={(e) => setGlobalPublishLimit(e.target.value)}
                  disabled={savingLimits}
                  className="mt-1"
                  required
                />
              </div>
            </div>

            <Button type="submit" size="sm" disabled={savingLimits}>
              {savingLimits ? "Saving..." : "Save global limits"}
            </Button>
          </form>
        </Card>
      )}

      <Card className="p-4">
        <h2 className="mb-3 text-sm font-semibold">Create user account</h2>
        <form onSubmit={createUser} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <Label htmlFor="create-user-email">Email address</Label>
              <Input
                id="create-user-email"
                type="email"
                maxLength={254}
                placeholder="user@example.com"
                value={newEmail}
                onChange={(e) => setNewEmail(e.target.value)}
                disabled={creatingUser}
                className="mt-1"
                required
              />
            </div>
            {!generatePassword && (
              <div>
                <Label htmlFor="create-user-password">Initial password (min 12 chars)</Label>
                <Input
                  id="create-user-password"
                  type="password"
                  minLength={12}
                  maxLength={128}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  disabled={creatingUser}
                  className="mt-1"
                  required
                />
              </div>
            )}
          </div>
          <label className="flex items-center gap-2 text-xs text-muted">
            <input
              type="checkbox"
              checked={generatePassword}
              onChange={(e) => setGeneratePassword(e.target.checked)}
              disabled={creatingUser}
              className="h-4 w-4 rounded border-border"
            />
            Generate a random 16-character password automatically
          </label>
          <Button type="submit" size="sm" disabled={creatingUser}>
            {creatingUser ? "Creating..." : "Create user"}
          </Button>
        </form>
      </Card>

      <div className="space-y-2.5">
        <h2 className="text-sm font-semibold">Users & workspaces ({users.length})</h2>
        {limits &&
          users.map((item) => (
            <AdminUserCard
              key={item.id}
              item={item}
              defaults={limits}
              onUpdated={(updated) => {
                setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)));
                apiFetch<AdminPlatformLimits>("/api/admin/limits").then(syncLimitsForm).catch(() => {});
              }}
              onClosed={() => {
                loadAdminData();
              }}
              onGeneratedPassword={(identity, password) =>
                setSecretBanner({ identity, password })
              }
              onNotice={setNotice}
              onError={setError}
            />
          ))}
      </div>
    </div>
  );
}
