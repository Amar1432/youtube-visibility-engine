"use client";

import { useState, type FormEvent } from "react";
import { AdminPlatformLimits, AdminPasswordResetResponse, AdminUserItem, apiFetch } from "@/lib/api";
import { Badge, Button, Card, Input, Label } from "@/components/ui";
import { formatKolkataDateTime } from "@/lib/utils";

interface AdminUserCardProps {
  item: AdminUserItem;
  defaults: AdminPlatformLimits;
  onUpdated: (updated: AdminUserItem) => void;
  onClosed: (userId: number) => void;
  onGeneratedPassword: (identity: string, password: string) => void;
  onNotice: (message: string) => void;
  onError: (message: string) => void;
}

function parseOptionalLimit(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isFinite(parsed) || parsed < 1) {
    throw new Error("Limit overrides must be whole numbers of at least 1.");
  }
  return parsed;
}

export function AdminUserCard({
  item,
  defaults,
  onUpdated,
  onClosed,
  onGeneratedPassword,
  onNotice,
  onError,
}: AdminUserCardProps) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [emailInput, setEmailInput] = useState(item.email ?? "");
  const [followInput, setFollowInput] = useState(
    item.follow_limit_override !== null ? String(item.follow_limit_override) : "",
  );
  const [genInput, setGenInput] = useState(
    item.daily_generation_limit_override !== null
      ? String(item.daily_generation_limit_override)
      : "",
  );
  const [pubInput, setPubInput] = useState(
    item.daily_publish_limit_override !== null ? String(item.daily_publish_limit_override) : "",
  );
  const [newPassword, setNewPassword] = useState("");
  const [confirmClose, setConfirmClose] = useState(false);

  const isClosed = item.closed_at !== null;
  const displayName = item.email || item.username || `User #${item.id}`;

  function syncDraftInputs(next: AdminUserItem) {
    setEmailInput(next.email ?? "");
    setFollowInput(
      next.follow_limit_override !== null ? String(next.follow_limit_override) : "",
    );
    setGenInput(
      next.daily_generation_limit_override !== null
        ? String(next.daily_generation_limit_override)
        : "",
    );
    setPubInput(
      next.daily_publish_limit_override !== null ? String(next.daily_publish_limit_override) : "",
    );
  }

  async function runAction(fn: () => Promise<void>) {
    setBusy(true);
    onError("");
    onNotice("");
    try {
      await fn();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function saveEmail(event: FormEvent) {
    event.preventDefault();
    await runAction(async () => {
      const updated = await apiFetch<AdminUserItem>(`/api/admin/users/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ email: emailInput }),
      });
      syncDraftInputs(updated);
      onUpdated(updated);
      onNotice(`Updated email for ${updated.email || displayName}.`);
    });
  }

  async function toggleSuspended() {
    await runAction(async () => {
      const updated = await apiFetch<AdminUserItem>(`/api/admin/users/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !item.is_active }),
      });
      syncDraftInputs(updated);
      onUpdated(updated);
      onNotice(
        updated.is_active
          ? `Reactivated ${displayName}.`
          : `Suspended ${displayName} and revoked active sessions.`,
      );
    });
  }

  async function saveWorkspaceLimits(event: FormEvent) {
    event.preventDefault();
    if (item.workspace_id === null) return;
    await runAction(async () => {
      const updated = await apiFetch<AdminUserItem>(
        `/api/admin/workspaces/${item.workspace_id}/limits`,
        {
          method: "PATCH",
          body: JSON.stringify({
            follow_limit: parseOptionalLimit(followInput),
            daily_generation_limit: parseOptionalLimit(genInput),
            daily_publish_limit: parseOptionalLimit(pubInput),
          }),
        },
      );
      syncDraftInputs(updated);
      onUpdated(updated);
      onNotice(`Saved workspace limits for ${displayName}.`);
    });
  }

  async function resetGenerationCounter() {
    if (item.workspace_id === null) return;
    await runAction(async () => {
      const updated = await apiFetch<AdminUserItem>(
        `/api/admin/workspaces/${item.workspace_id}/reset-generation-limit`,
        { method: "POST" },
      );
      syncDraftInputs(updated);
      onUpdated(updated);
      onNotice(`Reset today's generation count for ${displayName}.`);
    });
  }

  async function handlePasswordReset(body: {
    password?: string;
    generate_password?: boolean;
    send_reset_email?: boolean;
  }) {
    await runAction(async () => {
      const res = await apiFetch<AdminPasswordResetResponse>(
        `/api/admin/users/${item.id}/password`,
        { method: "POST", body: JSON.stringify(body) },
      );
      setNewPassword("");
      if (res.generated_password) {
        onGeneratedPassword(displayName, res.generated_password);
      } else if (res.status === "reset_link_sent") {
        onNotice(`Sent password reset link to ${displayName}.`);
      } else {
        onNotice(`Password updated for ${displayName}; existing sessions invalidated.`);
      }
    });
  }

  async function handleCloseAccount() {
    await runAction(async () => {
      await apiFetch(`/api/admin/users/${item.id}`, { method: "DELETE" });
      setConfirmClose(false);
      onClosed(item.id);
      onNotice(`Closed account ${displayName}.`);
    });
  }

  return (
    <Card className="p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold">{displayName}</h3>
            {item.is_superadmin && <Badge tone="warning">Superadmin</Badge>}
            <Badge tone={isClosed ? "danger" : item.is_active ? "success" : "danger"}>
              {isClosed ? "Closed" : item.is_active ? "Active" : "Suspended"}
            </Badge>
            <Badge tone={item.oauth_connected ? "success" : "neutral"}>
              {item.oauth_connected ? "YouTube connected" : "YouTube disconnected"}
            </Badge>
            <Badge tone={item.telegram_connected ? "success" : "neutral"}>
              {item.telegram_connected ? "Telegram connected" : "Telegram disconnected"}
            </Badge>
          </div>
          <p className="text-xs text-muted">
            User #{item.id}
            {item.workspace_id !== null ? ` · Workspace #${item.workspace_id}` : " · Legacy scope"}
            {item.username ? ` · Username: ${item.username}` : ""}
            {" · Created: "}
            {formatKolkataDateTime(item.created_at)}
          </p>
          <p className="text-xs text-muted">
            Follows: <span className="font-medium text-foreground">{item.active_follows_count} / {item.effective_follow_limit}</span>
            {item.follow_limit_override !== null ? " (custom)" : ""}
            {" · "}
            Generations today: <span className="font-medium text-foreground">{item.generation_used_today} / {item.effective_daily_generation_limit}</span>
            {item.daily_generation_limit_override !== null ? " (custom)" : ""}
            {" · "}
            Publishes today: <span className="font-medium text-foreground">{item.publish_used_today} / {item.effective_daily_publish_limit}</span>
            {item.daily_publish_limit_override !== null ? " (custom)" : ""}
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {!isClosed && item.workspace_id !== null && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={resetGenerationCounter}
            >
              Reset generation count
            </Button>
          )}
          {!isClosed && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => setExpanded((prev) => !prev)}
            >
              {expanded ? "Hide controls" : "Manage"}
            </Button>
          )}
        </div>
      </div>

      {expanded && !isClosed && (
        <div className="mt-4 space-y-4 border-t border-border pt-4">
          {item.workspace_id !== null && (
            <form onSubmit={saveWorkspaceLimits} className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted">
                  Workspace limit overrides (leave blank to use global defaults)
                </p>
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <Label htmlFor={`follow-limit-${item.id}`}>Follow limit</Label>
                  <Input
                    id={`follow-limit-${item.id}`}
                    type="number"
                    min={1}
                    max={10000}
                    placeholder={`Default (${defaults.workspace_follow_limit})`}
                    value={followInput}
                    onChange={(e) => setFollowInput(e.target.value)}
                    disabled={busy}
                    className="mt-1"
                  />
                </div>
                <div>
                  <Label htmlFor={`gen-limit-${item.id}`}>Daily generation limit</Label>
                  <Input
                    id={`gen-limit-${item.id}`}
                    type="number"
                    min={1}
                    max={100000}
                    placeholder={`Default (${defaults.workspace_daily_generation_limit})`}
                    value={genInput}
                    onChange={(e) => setGenInput(e.target.value)}
                    disabled={busy}
                    className="mt-1"
                  />
                </div>
                <div>
                  <Label htmlFor={`pub-limit-${item.id}`}>Daily publish limit</Label>
                  <Input
                    id={`pub-limit-${item.id}`}
                    type="number"
                    min={1}
                    max={10000}
                    placeholder={`Default (${defaults.daily_publish_limit})`}
                    value={pubInput}
                    onChange={(e) => setPubInput(e.target.value)}
                    disabled={busy}
                    className="mt-1"
                  />
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button type="submit" size="sm" disabled={busy}>
                  Save workspace limits
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() => {
                    setFollowInput("");
                    setGenInput("");
                    setPubInput("");
                  }}
                >
                  Clear overrides
                </Button>
              </div>
            </form>
          )}

          <div className="grid gap-4 border-t border-border pt-4 md:grid-cols-2">
            <form onSubmit={saveEmail} className="space-y-2">
              <Label htmlFor={`email-${item.id}`}>Account email</Label>
              <div className="flex gap-2">
                <Input
                  id={`email-${item.id}`}
                  type="email"
                  maxLength={254}
                  value={emailInput}
                  onChange={(e) => setEmailInput(e.target.value)}
                  disabled={busy}
                  required
                />
                <Button type="submit" size="sm" variant="outline" disabled={busy}>
                  Update
                </Button>
              </div>
            </form>

            <div className="space-y-2">
              <Label htmlFor={`pw-${item.id}`}>Password reset (min 12 chars)</Label>
              <div className="flex flex-wrap gap-2">
                <Input
                  id={`pw-${item.id}`}
                  type="password"
                  minLength={12}
                  maxLength={128}
                  placeholder="Set new password..."
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  disabled={busy}
                  className="min-w-[160px] flex-1"
                />
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy || newPassword.length < 12}
                  onClick={() => handlePasswordReset({ password: newPassword })}
                >
                  Set
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => handlePasswordReset({ generate_password: true })}
                >
                  Generate
                </Button>
                {item.email && item.email_verified_at && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => handlePasswordReset({ send_reset_email: true })}
                  >
                    Email link
                  </Button>
                )}
              </div>
            </div>
          </div>

          {!item.is_superadmin && (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
              <Button
                type="button"
                size="sm"
                variant={item.is_active ? "outline" : "primary"}
                disabled={busy}
                onClick={toggleSuspended}
              >
                {item.is_active ? "Suspend account" : "Reactivate account"}
              </Button>

              {!confirmClose ? (
                <Button
                  type="button"
                  size="sm"
                  variant="danger"
                  disabled={busy}
                  onClick={() => setConfirmClose(true)}
                >
                  Delete / Close account
                </Button>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-red-600 dark:text-red-400">
                    Revoke integrations and close this account?
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="danger"
                    disabled={busy}
                    onClick={handleCloseAccount}
                  >
                    Confirm close
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => setConfirmClose(false)}
                  >
                    Cancel
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
