"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { AccountFrame } from "@/components/account-frame";
import { SignInForm } from "@/components/sign-in-form";
import { Button, Input } from "@/components/ui";
import { ApiError, apiFetch } from "@/lib/api";

function useAccountLink(mode: "verify" | "reset") {
  const [link, setLink] = useState<{ purpose: string; token: string } | null>();
  const captured = useRef(false);

  useEffect(() => {
    function read() {
      if (captured.current && !window.location.hash) return;
      captured.current = true;
      const fragment = new URLSearchParams(window.location.hash.slice(1));
      const purposes = mode === "verify" ? ["register", "enroll"] : ["reset"];
      const purpose = purposes.find((key) => fragment.has(key));
      const token = purpose ? fragment.get(purpose) : null;
      setLink(purpose && token && /^[A-Za-z0-9_-]{43}$/.test(token) ? { purpose, token } : null);
      if (window.location.hash) {
        window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
      }
    }
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, [mode]);

  return link;
}

export function AccountLinkForm({ mode }: { mode: "verify" | "reset" }) {
  const link = useAccountLink(mode);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [complete, setComplete] = useState(false);
  const [needsSignIn, setNeedsSignIn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const enrollment = link?.purpose === "enroll";
  const registration = link?.purpose === "register";
  const title = registration ? "Choose a password" : mode === "verify" ? "Verify your email" : "Set a new password";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!link) return;
    if (!enrollment && password !== confirm) {
      setError("The passwords don’t match.");
      return;
    }
    const path = enrollment ? "/email/verify" : registration ? "/register/verify" : "/password/reset";
    setBusy(true);
    setError("");
    try {
      await apiFetch("/api/auth" + path, {
        method: "POST",
        body: JSON.stringify(enrollment ? { token: link.token } : { token: link.token, password }),
      });
      setPassword("");
      setConfirm("");
      setComplete(true);
    } catch (err) {
      if (enrollment && err instanceof ApiError && err.status === 401) {
        setNeedsSignIn(true);
      } else {
        setError(err instanceof Error ? err.message : "Could not use this link. Try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  const requestHref = mode === "reset" ? "/forgot-password" : enrollment ? "/settings#account-email" : "/register";
  if (complete) {
    return (
      <AccountFrame
        title={enrollment ? "Email verified" : registration ? "Your workspace is ready" : "Password updated"}
        description={enrollment ? "You can now sign in with this email address." : "Sign in with your email address and new password."}
      >
        <Link className="text-sm font-semibold underline underline-offset-4" href={registration ? "/onboarding" : enrollment ? "/settings" : "/"}>
          {enrollment ? "Back to settings" : "Sign in"}
        </Link>
      </AccountFrame>
    );
  }

  return (
    <AccountFrame title={title} description={link && !enrollment ? "Use at least 12 characters." : undefined}>
      {link === undefined ? <p role="status" className="text-sm text-muted">Reading email link…</p> : !link ? (
        <div className="space-y-3 text-sm">
          <p>This link is missing or invalid. Open the latest link from your email or request a new one.</p>
          <Link href={requestHref} className="underline underline-offset-4">Request a new link</Link>
          {mode === "verify" && (
            <Link href="/settings#account-email" className="ml-4 underline underline-offset-4">Account settings</Link>
          )}
        </div>
      ) : needsSignIn ? (
        <div className="space-y-4">
          <p className="text-sm text-muted">Sign in to the admin account that requested this email link.</p>
          <SignInForm adminFirst onSignedIn={() => setNeedsSignIn(false)} />
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          {!enrollment && (
            <>
              <label className="block text-sm font-medium">
                New password
                <Input type="password" autoComplete="new-password" minLength={12} maxLength={128}
                  className="mt-1.5" required value={password}
                  onChange={(event) => setPassword(event.target.value)} />
              </label>
              <label className="block text-sm font-medium">
                Confirm password
                <Input type="password" autoComplete="new-password" minLength={12} maxLength={128}
                  className="mt-1.5" required value={confirm}
                  onChange={(event) => setConfirm(event.target.value)} />
              </label>
            </>
          )}
          {error && (
            <div className="space-y-1 text-sm">
              <p role="alert" className="text-red-700 dark:text-red-400">{error}</p>
              <Link href={requestHref} className="underline underline-offset-4">Request a new link</Link>
            </div>
          )}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? "Saving…" : enrollment ? "Verify email address" : registration ? "Create workspace" : "Update password"}
          </Button>
        </form>
      )}
    </AccountFrame>
  );
}
