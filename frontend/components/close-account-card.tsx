"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Card, Input } from "@/components/ui";
import { apiFetch } from "@/lib/api";

export function CloseAccountCard() {
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleClose(e: React.FormEvent) {
    e.preventDefault();
    if (!confirm || !password) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch<{ status: string }>("/api/auth/close", {
        method: "POST",
        body: JSON.stringify({ password, confirm: true }),
      });
      window.location.href = "/";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to close account");
      setBusy(false);
    }
  }

  return (
    <Card id="close-account" className="space-y-3 p-4">
      <div>
        <h2 className="text-sm font-semibold">Close account</h2>
        <p className="mt-0.5 text-[13px] text-muted">
          Closing your account immediately signs you out, revokes connected Google and Telegram
          credentials, stops channel monitoring, and deletes drafts. Minimum records for uncertain
          sends or daily posting limits are kept under the{" "}
          <Link href="/privacy" className="underline underline-offset-4">
            retention schedule
          </Link>
          .
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-500/30 bg-red-500/10 p-2.5 text-xs text-red-600 dark:text-red-400"
        >
          {error}
        </div>
      )}

      <form onSubmit={handleClose} className="space-y-2.5 max-w-sm">
        <div className="space-y-1">
          <label htmlFor="close-account-password" className="text-xs font-medium">
            Current password
          </label>
          <Input
            id="close-account-password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        <label className="flex items-start gap-2 text-[13px]">
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-primary"
            checked={confirm}
            onChange={(e) => setConfirm(e.target.checked)}
          />
          <span>I understand this permanently closes my account.</span>
        </label>
        <Button type="submit" variant="danger" size="sm" disabled={busy || !confirm || !password}>
          {busy ? "Closing..." : "Close account"}
        </Button>
      </form>
    </Card>
  );
}
