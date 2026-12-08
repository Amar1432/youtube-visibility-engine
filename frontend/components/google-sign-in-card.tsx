"use client";

import { useEffect, useState } from "react";
import { Button, Card } from "@/components/ui";
import { apiFetch } from "@/lib/api";

export function GoogleSignInCard() {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState("");
  useEffect(() => setResult(new URLSearchParams(window.location.search).get("google_signin") ?? ""), []);

  async function link() {
    setBusy(true);
    setError("");
    try {
      const response = await apiFetch<{ authorization_url: string }>("/api/auth/google/link", { method: "POST" });
      window.location.assign(response.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to connect Google sign-in.");
      setBusy(false);
    }
  }

  return (
    <Card className="space-y-3 p-4">
      <h2 className="text-sm font-semibold">Google sign-in</h2>
      <p className="text-sm text-muted">Link a Google account to sign in. This does not connect YouTube publishing.</p>
      {result === "linked" && <p className="text-sm text-emerald-700">Google sign-in linked.</p>}
      {result && result !== "linked" && <p role="alert" className="text-sm text-red-700">Could not link Google sign-in. The account may already be linked or your session may have expired.</p>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <Button type="button" disabled={busy} onClick={link}>{busy ? "Connecting…" : "Link Google sign-in"}</Button>
    </Card>
  );
}
