"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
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
    <div className="space-y-5">
      <form onSubmit={signIn} className="space-y-4">
        <div>
          <label htmlFor="signin-identity" className="mb-1.5 block text-sm font-medium">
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
          <label htmlFor="signin-password" className="mb-1.5 block text-sm font-medium">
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
        {error && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{error}</p>}
        <Button type="submit" className="w-full" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <div className="flex flex-wrap justify-between gap-3 text-sm">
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
