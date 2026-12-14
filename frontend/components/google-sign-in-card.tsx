"use client";

import { useEffect, useState } from "react";
import { Button, Card } from "@/components/ui";
import { useToast } from "@/components/toast-provider";
import { apiFetch } from "@/lib/api";

export function GoogleSignInCard() {
  const toast = useToast();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState("");
  useEffect(() => setResult(new URLSearchParams(window.location.search).get("google_signin") ?? ""), []);

  async function link() {
    setBusy(true);
    setError("");
    try {
      const response = await toast.track(
        apiFetch<{ authorization_url: string }>("/api/auth/google/link", { method: "POST" }),
        {
          pending: "Starting Google sign-in link...",
          success: "Redirecting to Google...",
          error: (err) =>
            err instanceof Error ? err.message : "Unable to connect Google sign-in.",
        },
      );
      window.location.assign(response.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to connect Google sign-in.");
      setBusy(false);
    }
  }

  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 space-y-0.5">
          <h2 className="text-[13px] font-semibold">Google sign-in</h2>
          <p className="text-xs text-muted">
            Link a Google account to sign in. Does not connect YouTube publishing.
          </p>
        </div>
        <Button type="button" className="shrink-0" loading={busy} onClick={link}>
          {busy ? "Connecting…" : "Link Google sign-in"}
        </Button>
      </div>
      {result === "linked" && (
        <p className="text-xs text-emerald-700 dark:text-emerald-300">Google sign-in linked.</p>
      )}
      {result && result !== "linked" && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          Could not link Google sign-in. The account may already be linked or your session may have expired.
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
    </Card>
  );
}
