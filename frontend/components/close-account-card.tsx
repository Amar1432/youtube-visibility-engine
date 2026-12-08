"use client";

import Link from "next/link";
import { useState } from "react";
import { AlertTriangle, Eye, EyeOff, Lock } from "lucide-react";
import { Badge, Button, Card, Input, Label } from "@/components/ui";
import { apiFetch } from "@/lib/api";

export function CloseAccountCard() {
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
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
    <Card
      id="close-account"
      className="space-y-3.5 border-red-500/35 bg-red-500/[0.04] p-4"
    >
      <div className="flex items-start gap-3">
        <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-red-500/35 bg-red-500/10 text-red-600 dark:text-red-400">
          <AlertTriangle className="h-4 w-4" />
        </span>
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold">Close Account</h2>
            <Badge tone="danger">Irreversible</Badge>
          </div>
          <p className="mt-0.5 text-xs text-muted">
            Closing your account immediately signs you out, revokes connected Google and Telegram
            credentials, stops channel monitoring, and deletes drafts. Minimum records for uncertain
            sends or daily posting limits are kept under the{" "}
            <Link href="/privacy" className="underline underline-offset-4">
              retention schedule
            </Link>
            .
          </p>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-500/30 bg-red-500/10 p-2.5 text-xs text-red-600 dark:text-red-400"
        >
          {error}
        </div>
      )}

      <form onSubmit={handleClose} className="space-y-3 border-t border-red-500/20 pt-3.5">
        <div className="max-w-sm space-y-1">
          <Label htmlFor="close-account-password">Current password</Label>
          <div className="relative">
            <Input
              id="close-account-password"
              type={showPassword ? "text" : "password"}
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="pr-9"
            />
            <button
              type="button"
              onClick={() => setShowPassword((prev) => !prev)}
              aria-label={showPassword ? "Hide password" : "Show password"}
              className="absolute top-1/2 right-2.5 -translate-y-1/2 text-muted hover:text-foreground"
            >
              {showPassword ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <label className="flex items-center gap-2 text-[13px]">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={confirm}
              onChange={(e) => setConfirm(e.target.checked)}
            />
            <span>I understand this permanently closes my account.</span>
          </label>
          <Button
            type="submit"
            variant="danger"
            size="sm"
            disabled={busy || !confirm || !password}
          >
            <Lock className="h-3.5 w-3.5" />
            {busy ? "Closing..." : "Permanently Close Account"}
          </Button>
        </div>
      </form>
    </Card>
  );
}
