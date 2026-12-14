"use client";

import Link from "next/link";
import { useState } from "react";
import { AlertTriangle, Eye, EyeOff, Lock } from "lucide-react";
import { Badge, Button, Card, Input, Label } from "@/components/ui";
import { useToast } from "@/components/toast-provider";
import { apiFetch } from "@/lib/api";

export function CloseAccountCard() {
  const toast = useToast();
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
      await toast.track(
        apiFetch<{ status: string }>("/api/auth/close", {
          method: "POST",
          body: JSON.stringify({ password, confirm: true }),
        }),
        {
          pending: "Closing account...",
          success: "Account closed.",
          error: (err) => (err instanceof Error ? err.message : "Failed to close account"),
        },
      );
      window.location.href = "/";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to close account");
      setBusy(false);
    }
  }

  return (
    <Card
      id="close-account"
      className="space-y-4 border-red-500/35 bg-red-500/[0.04] p-4"
    >
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <AlertTriangle
            className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400"
            aria-hidden="true"
          />
          <h2 className="text-[15px] font-semibold">Close Account</h2>
          <Badge tone="danger" className="rounded-full px-2.5 py-0.5 text-xs">
            Irreversible
          </Badge>
        </div>
        <p className="text-xs text-red-900/85 dark:text-red-200/90">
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

      <form onSubmit={handleClose} className="space-y-4">
        <div className="max-w-md space-y-1.5">
          <Label htmlFor="close-account-password">Current password</Label>
          <div className="relative">
            <Input
              id="close-account-password"
              type={showPassword ? "text" : "password"}
              autoComplete="current-password"
              placeholder="Enter your current password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="pr-9"
            />
            <button
              type="button"
              onClick={() => setShowPassword((prev) => !prev)}
              aria-pressed={showPassword}
              aria-label={showPassword ? "Hide password" : "Show password"}
              className="absolute top-1/2 right-1.5 inline-flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-sm text-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring"
            >
              {showPassword ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>

        <div className="flex flex-col gap-3 border-t border-red-500/20 pt-3 sm:flex-row sm:items-center sm:justify-between">
          <label className="flex cursor-pointer items-center gap-2 text-xs select-none">
            <input
              type="checkbox"
              className="size-4 rounded-sm accent-red-600"
              checked={confirm}
              onChange={(e) => setConfirm(e.target.checked)}
            />
            <span>I understand this permanently closes my account.</span>
          </label>
          <Button
            type="submit"
            variant="danger"
            loading={busy}
            disabled={!confirm || !password}
            className="shrink-0"
          >
            {!busy && <Lock className="h-3.5 w-3.5" />}
            {busy ? "Closing..." : "Permanently Close Account"}
          </Button>
        </div>
      </form>
    </Card>
  );
}
