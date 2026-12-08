"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { Button, Input } from "@/components/ui";
import { apiFetch, type User } from "@/lib/api";

export function SignInForm({
  onSignedIn,
  adminFirst = false,
}: {
  onSignedIn: (user: User) => void;
  adminFirst?: boolean;
}) {
  const [useUsername, setUseUsername] = useState(adminFirst);
  const [identity, setIdentity] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [googleResult, setGoogleResult] = useState("");
  useEffect(() => setGoogleResult(new URLSearchParams(window.location.search).get("google_signin") ?? ""), []);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ [useUsername ? "username" : "email"]: identity, password }),
      });
      const user = await apiFetch<User>("/api/auth/me");
      setPassword("");
      onSignedIn(user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <a href="/api/auth/google/start" className="flex w-full justify-center rounded-md border border-border px-4 py-2 text-sm font-medium hover:bg-surface-muted">Continue with Google</a>
      {googleResult === "link_required" && (
        <p role="alert" className="text-xs text-red-700">Sign in with your existing account first, then link Google in Settings.</p>
      )}
      {["failed", "invalid", "unavailable"].includes(googleResult) && (
        <p role="alert" className="text-xs text-red-700">Google sign-in could not be completed. Try again or use your password.</p>
      )}
      <form onSubmit={signIn} className="space-y-3.5">
        <div>
          <label htmlFor="signin-identity" className="mb-1 block text-xs font-medium">
            {useUsername ? "Admin username" : "Email address"}
          </label>
          <Input
            id="signin-identity"
            type={useUsername ? "text" : "email"}
            autoComplete="username"
            maxLength={useUsername ? 64 : 254}
            value={identity}
            onChange={(event) => setIdentity(event.target.value)}
            required
          />
        </div>
        <div>
          <label htmlFor="signin-password" className="mb-1 block text-xs font-medium">
            Password
          </label>
          <Input
            id="signin-password"
            type="password"
            autoComplete="current-password"
            maxLength={128}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </div>
        {error && <p role="alert" className="text-xs text-red-700 dark:text-red-400">{error}</p>}
        <Button type="submit" className="w-full" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <div className="flex flex-wrap justify-between gap-3 text-xs">
        <button
          type="button"
          className="text-muted underline underline-offset-4 hover:text-foreground"
          onClick={() => { setUseUsername(!useUsername); setIdentity(""); setError(""); }}
          disabled={busy}
        >
          {useUsername ? "Sign in with email" : "Use an admin username"}
        </button>
        <Link className="underline underline-offset-4" href="/forgot-password">
          Forgot password?
        </Link>
      </div>
    </div>
  );
}
