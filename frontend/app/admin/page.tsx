"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Lock, Search } from "lucide-react";
import { AdminUserCard } from "@/components/admin-user-card";
import { useToast } from "@/components/toast-provider";
import { Badge, Button, Card, Input, Label } from "@/components/ui";
import {
  AdminPlatformLimits,
  AdminUserCreatedResponse,
  AdminUserItem,
  apiFetch,
  User,
} from "@/lib/api";
import { cn } from "@/lib/utils";

interface GeneratedSecretBanner {
  identity: string;
  password: string;
}

function CapacityCard({
  label,
  used,
  limit,
  suffix,
  barClass,
}: {
  label: string;
  used: number;
  limit: number;
  suffix: string;
  barClass: string;
}) {
  const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <Card className="flex h-full flex-col justify-between gap-2 p-3.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-muted">{label}</span>
        <span className="font-mono text-xs text-muted tabular-nums">
          {pct}% {suffix}
        </span>
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-lg font-semibold text-foreground tabular-nums">
          {used} / {limit}
        </span>
      </div>
      <div
        className="h-1.5 w-full overflow-hidden rounded-full bg-surface-muted"
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={`${label} ${suffix}`}
      >
        <div
          className={cn("h-full rounded-full transition-all", barClass)}
          style={{ width: `${Math.max(used > 0 ? 4 : 0, pct)}%` }}
        />
      </div>
    </Card>
  );
}

export default function AdminPage() {
  const toast = useToast();
  const [me, setMe] = useState<User | null>(null);
  const [limits, setLimits] = useState<AdminPlatformLimits | null>(null);
  const [users, setUsers] = useState<AdminUserItem[]>([]);
  const [userSearch, setUserSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [savingLimits, setSavingLimits] = useState(false);
  const [creatingUser, setCreatingUser] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [secretBanner, setSecretBanner] = useState<GeneratedSecretBanner | null>(null);

  const [registrationEnabled, setRegistrationEnabled] = useState(false);
  const [transcriptEnabled, setTranscriptEnabled] = useState(false);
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
    setTranscriptEnabled(next.transcript_enabled);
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
    const values: Array<[string, number]> = [
      [maxAccounts, 100000], [maxChannels, 100000], [defaultFollowLimit, 10000],
      [defaultGenLimit, 100000], [globalGenLimit, 1000000],
      [defaultPublishLimit, 10000], [globalPublishLimit, 1000000],
    ];
    if (values.some(([value, max]) => !/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value) < 1 || Number(value) > max)) {
      setError("Enter whole numbers within the allowed ranges for all limits.");
      setNotice("");
      return;
    }
    setSavingLimits(true);
    setError("");
    setNotice("");
    try {
      const updated = await toast.track(
        apiFetch<AdminPlatformLimits>("/api/admin/limits", {
          method: "PATCH",
          body: JSON.stringify({
            registration_enabled: registrationEnabled,
            transcript_enabled: transcriptEnabled,
            max_active_accounts: Number.parseInt(maxAccounts, 10),
            max_monitored_channels: Number.parseInt(maxChannels, 10),
            workspace_follow_limit: Number.parseInt(defaultFollowLimit, 10),
            workspace_daily_generation_limit: Number.parseInt(defaultGenLimit, 10),
            global_daily_generation_limit: Number.parseInt(globalGenLimit, 10),
            daily_publish_limit: Number.parseInt(defaultPublishLimit, 10),
            global_daily_publish_limit: Number.parseInt(globalPublishLimit, 10),
          }),
        }),
        {
          pending: "Saving global platform limits...",
          success: "Saved global platform limits.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to save global limits",
        },
      );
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
      const created = await toast.track(
        apiFetch<AdminUserCreatedResponse>("/api/admin/users", {
          method: "POST",
          body: JSON.stringify(body),
        }),
        {
          pending: "Creating user account...",
          success: (res) => `Created user ${res.user.email || `#${res.user.id}`}.`,
          error: (err) => (err instanceof Error ? err.message : "Failed to create user"),
        },
      );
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

  const filteredUsers = useMemo(() => {
    const q = userSearch.trim().toLowerCase();
    if (!q) return users;
    return users.filter((u) => {
      const hay = [
        u.email ?? "",
        u.username ?? "",
        u.is_superadmin ? "superadmin" : "",
        `user #${u.id}`,
        u.workspace_id !== null ? `workspace #${u.workspace_id}` : "",
        u.is_active ? "active" : "suspended",
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [users, userSearch]);

  if (loading) {
    return <p className="text-[13px] text-muted">Loading admin console...</p>;
  }

  if (!me?.is_superadmin) {
    return (
      <Card className="p-5">
        <h1 className="text-base font-semibold">Superadmin access required</h1>
        <p className="mt-1 text-[13px] text-muted">
          Only the platform superadmin account can manage global defaults, workspace limits, and
          users.
        </p>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <header className="space-y-1 pb-1">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Superadmin</h1>
          <Badge tone="success" className="gap-1 rounded-full px-2.5">
            <Lock className="h-3 w-3" aria-hidden="true" />
            Workspace Isolation Active
          </Badge>
        </div>
        <p className="max-w-3xl text-[13px] text-muted">
          Manage default platform limits, per-workspace overrides, and user accounts. Private user
          drafts, OAuth tokens, and Telegram credentials remain isolated.
        </p>
      </header>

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
              <p className="font-mono text-sm font-semibold select-all">{secretBanner.password}</p>
              <p className="text-xs text-muted">
                Copy and share this password now. It is not stored in plaintext and cannot be
                viewed again.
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
        <section
          aria-label="Platform capacity metrics"
          className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
        >
          <CapacityCard
            label="Active Accounts"
            used={limits.active_accounts_count}
            limit={limits.max_active_accounts}
            suffix="capacity"
            barClass="bg-emerald-500"
          />
          <CapacityCard
            label="Monitored Channels"
            used={limits.monitored_channels_count}
            limit={limits.max_monitored_channels}
            suffix="capacity"
            barClass="bg-emerald-500"
          />
          <CapacityCard
            label="Generations Today"
            used={limits.global_generation_used_today}
            limit={limits.global_daily_generation_limit}
            suffix="daily quota"
            barClass="bg-blue-500"
          />
          <CapacityCard
            label="Publishes Today"
            used={limits.global_publish_used_today}
            limit={limits.global_daily_publish_limit}
            suffix="daily limit"
            barClass="bg-emerald-500"
          />
        </section>
      )}

      <section
        aria-label="Global configuration and user provisioning"
        className="grid grid-cols-1 items-stretch gap-4 lg:grid-cols-[65fr_35fr]"
      >
        {limits && (
          <Card className="flex h-full flex-col justify-between p-4">
            <form onSubmit={saveGlobalLimits} className="flex h-full flex-col justify-between gap-4">
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
                  <h2 className="text-[15px] font-semibold tracking-tight">
                    Global Defaults &amp; Limits
                  </h2>
                  <div className="flex items-center gap-2">
                    <span id="public-reg-label" className="text-xs font-medium text-muted">
                      Public Registration
                    </span>
                    <button
                      type="button"
                      id="public-reg-switch"
                      role="switch"
                      aria-checked={registrationEnabled}
                      aria-labelledby="public-reg-label"
                      disabled={savingLimits}
                      onClick={() => setRegistrationEnabled((prev) => !prev)}
                      className={cn(
                        "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50",
                        registrationEnabled ? "bg-emerald-500" : "bg-surface-muted border border-border",
                      )}
                    >
                      <span
                        className={cn(
                          "pointer-events-none inline-block h-4 w-4 rounded-full transition-transform",
                          registrationEnabled
                            ? "translate-x-4 bg-zinc-950"
                            : "translate-x-0.5 bg-muted",
                        )}
                      />
                    </button>
                  </div>
                </div>

                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={transcriptEnabled} onChange={(event) => setTranscriptEnabled(event.target.checked)} disabled={savingLimits} className="size-4 accent-primary" />
                  Enable transcript context for every user
                </label>
                <p className="text-xs text-muted">When off, only individually enabled users use transcripts.</p>

                <fieldset className="space-y-2">
                  <legend className="text-[11px] font-medium uppercase tracking-wider text-muted">
                    Per-Workspace Defaults
                  </legend>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div>
                      <Label htmlFor="global-follow-limit" className="text-muted">
                        Default follow limit
                      </Label>
                      <Input
                        id="global-follow-limit"
                        type="text"
                        inputMode="numeric"
                        value={defaultFollowLimit}
                        onChange={(e) => setDefaultFollowLimit(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                    <div>
                      <Label htmlFor="global-ws-gen-limit" className="text-muted">
                        Daily generations
                      </Label>
                      <Input
                        id="global-ws-gen-limit"
                        type="text"
                        inputMode="numeric"
                        value={defaultGenLimit}
                        onChange={(e) => setDefaultGenLimit(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                    <div>
                      <Label htmlFor="global-ws-pub-limit" className="text-muted">
                        Daily publishes
                      </Label>
                      <Input
                        id="global-ws-pub-limit"
                        type="text"
                        inputMode="numeric"
                        value={defaultPublishLimit}
                        onChange={(e) => setDefaultPublishLimit(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                  </div>
                </fieldset>

                <fieldset className="space-y-2">
                  <legend className="text-[11px] font-medium uppercase tracking-wider text-muted">
                    Platform Capacity Caps
                  </legend>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
                    <div>
                      <Label htmlFor="global-max-accounts" className="text-muted">
                        Max accounts
                      </Label>
                      <Input
                        id="global-max-accounts"
                        type="text"
                        inputMode="numeric"
                        value={maxAccounts}
                        onChange={(e) => setMaxAccounts(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                    <div>
                      <Label htmlFor="global-max-channels" className="text-muted">
                        Max channels
                      </Label>
                      <Input
                        id="global-max-channels"
                        type="text"
                        inputMode="numeric"
                        value={maxChannels}
                        onChange={(e) => setMaxChannels(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                    <div>
                      <Label htmlFor="global-gen-cap" className="text-muted">
                        Global generations
                      </Label>
                      <Input
                        id="global-gen-cap"
                        type="text"
                        inputMode="numeric"
                        value={globalGenLimit}
                        onChange={(e) => setGlobalGenLimit(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                    <div>
                      <Label htmlFor="global-pub-cap" className="text-muted">
                        Global publishes
                      </Label>
                      <Input
                        id="global-pub-cap"
                        type="text"
                        inputMode="numeric"
                        value={globalPublishLimit}
                        onChange={(e) => setGlobalPublishLimit(e.target.value)}
                        disabled={savingLimits}
                        className="mt-1 font-mono tabular-nums"
                        required
                      />
                    </div>
                  </div>
                </fieldset>
              </div>

              <div className="flex justify-end border-t border-border pt-3">
                <Button type="submit" loading={savingLimits}>
                  {savingLimits ? "Saving..." : "Save Global Limits"}
                </Button>
              </div>
            </form>
          </Card>
        )}

        <Card className="flex h-full flex-col justify-between p-4">
          <form onSubmit={createUser} className="flex h-full flex-col justify-between gap-4">
            <div className="space-y-4">
              <div className="space-y-0.5 border-b border-border pb-3">
                <h2 className="text-[15px] font-semibold tracking-tight">Create User Account</h2>
                <p className="text-[13px] text-muted">
                  Provision a new workspace and account
                </p>
              </div>

              <div className="space-y-3">
                <div>
                  <Label htmlFor="create-user-email" className="text-muted">
                    Email address
                  </Label>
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
                    <Label htmlFor="create-user-password" className="text-muted">
                      Initial password (min 12 chars)
                    </Label>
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

                <label className="flex cursor-pointer items-start gap-2.5">
                  <input
                    type="checkbox"
                    checked={generatePassword}
                    onChange={(e) => setGeneratePassword(e.target.checked)}
                    disabled={creatingUser}
                    className="mt-0.5 h-4 w-4 rounded border-border"
                  />
                  <span className="flex flex-col gap-0.5">
                    <span className="text-xs font-medium text-foreground">
                      Auto-generate 16-char password
                    </span>
                    <span className="text-xs text-muted">
                      New users receive a verification link.
                    </span>
                  </span>
                </label>
              </div>
            </div>

            <div className="border-t border-border pt-3">
              <Button type="submit" className="w-full" loading={creatingUser}>
                {creatingUser ? "Creating..." : "Create User"}
              </Button>
            </div>
          </form>
        </Card>
      </section>

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border p-4">
          <div className="flex items-center gap-2">
            <h2 className="text-[15px] font-semibold tracking-tight">Users &amp; Workspaces</h2>
            <Badge className="rounded-full px-2 font-mono tabular-nums">
              {filteredUsers.length}
            </Badge>
          </div>

          <div className="relative w-full sm:w-64">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
            />
            <Input
              id="filter-users-input"
              aria-label="Filter users"
              type="search"
              placeholder="Filter users..."
              value={userSearch}
              onChange={(e) => setUserSearch(e.target.value)}
              className="pl-8"
            />
          </div>
        </div>

        <div className="w-full overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b border-border bg-surface-muted/40">
                <th
                  scope="col"
                  className="px-4 py-2.5 text-[11px] font-medium uppercase tracking-wider text-muted whitespace-nowrap"
                >
                  User &amp; Workspace
                </th>
                <th
                  scope="col"
                  className="px-4 py-2.5 text-[11px] font-medium uppercase tracking-wider text-muted whitespace-nowrap"
                >
                  Integrations
                </th>
                <th
                  scope="col"
                  className="px-4 py-2.5 text-[11px] font-medium uppercase tracking-wider text-muted whitespace-nowrap"
                >
                  Daily Usage
                </th>
                <th
                  scope="col"
                  className="px-4 py-2.5 text-right text-[11px] font-medium uppercase tracking-wider text-muted whitespace-nowrap"
                >
                  Actions
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {filteredUsers.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-4 py-6 text-center text-[13px] text-muted">
                    No matching users.
                  </td>
                </tr>
              ) : (
                limits &&
                filteredUsers.map((item) => (
                  <AdminUserCard
                    key={item.id}
                    item={item}
                    defaults={limits}
                    onUpdated={(updated) => {
                      setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)));
                      apiFetch<AdminPlatformLimits>("/api/admin/limits")
                        .then(syncLimitsForm)
                        .catch(() => {});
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
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
