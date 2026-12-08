"use client";

import { Mail } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button, Input } from "@/components/ui";
import { apiFetch } from "@/lib/api";

const ENDPOINTS = {
  register: "/api/auth/register",
  reset: "/api/auth/password/forgot",
  enroll: "/api/auth/email/enroll",
};

export function AccountEmailForm({
  purpose,
  fullWidthButton = false,
}: {
  purpose: keyof typeof ENDPOINTS;
  fullWidthButton?: boolean;
}) {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function requestLink(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setSent(false);
    setError("");
    try {
      await apiFetch(ENDPOINTS[purpose], {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not request a link. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={requestLink} className="space-y-3.5">
      <label className="block text-xs font-medium text-foreground">
        Email address
        <Input
          type="email"
          autoComplete="email"
          placeholder="you@example.com"
          maxLength={254}
          value={email}
          className="mt-1.5"
          onChange={(event) => {
            setEmail(event.target.value);
            setSent(false);
            setError("");
          }}
          required
        />
      </label>
      {sent && (
        <p role="status" className="rounded-md bg-surface-muted p-2.5 text-xs text-muted">
          If this address can receive a link, it will arrive shortly. You can request another after
          one minute.
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-red-700 dark:text-red-400">
          {error}
        </p>
      )}
      <Button
        type="submit"
        className={fullWidthButton ? "w-full" : "w-full sm:w-auto"}
        disabled={busy}
      >
        <Mail className="h-3.5 w-3.5" aria-hidden="true" />
        {busy ? "Sending…" : sent ? "Request another link" : "Send email link"}
      </Button>
      {purpose === "register" && (
        <p className="text-xs text-muted">
          We&apos;ll email you a secure one-time link to set your password.
        </p>
      )}
    </form>
  );
}
