"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AccountFrame } from "@/components/account-frame";
import { apiFetch } from "@/lib/api";

interface Notices {
  support_contact: string;
  retry_detail_retention_days: number;
  youtube_data_retention_days: number;
  closed_account_retention_days: number;
  public_signup_enabled: boolean;
}

export default function PrivacyPage() {
  const [notices, setNotices] = useState<Notices | null>(null);

  useEffect(() => {
    apiFetch<Notices>("/api/auth/notices")
      .then(setNotices)
      .catch(() => null);
  }, []);

  const retryDays = notices?.retry_detail_retention_days ?? 7;
  const ytDays = notices?.youtube_data_retention_days ?? 30;
  const closedDays = notices?.closed_account_retention_days ?? 30;
  const support = notices?.support_contact?.trim();

  return (
    <AccountFrame
      title="Privacy, retention & support"
      description="How workspace data, integrations, and account closure are handled."
    >
      <div className="space-y-4 text-sm leading-relaxed text-muted">
        <section className="space-y-1">
          <h2 className="font-medium text-foreground">Data we store</h2>
          <p>
            Your account stores your sign-in credentials, followed YouTube channel preferences,
            generated comment drafts, review decisions, and any optional Google OAuth or Telegram
            bot credentials you connect (encrypted at rest).
          </p>
        </section>

        <section className="space-y-1">
          <h2 className="font-medium text-foreground">Retention schedule</h2>
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Retry and error diagnostics on settled videos, plus Telegram webhook update IDs, are
              cleared after {retryDays} days.
            </li>
            <li>
              Stored YouTube video metadata is refreshed for active followers or scrubbed after{" "}
              {ytDays} days.
            </li>
            <li>
              Closed accounts immediately revoke integrations, stop follows, and delete drafts;
              minimum records needed to reconcile uncertain sends or enforce daily posting caps are
              retained for {closedDays} days before final purge.
            </li>
          </ul>
        </section>

        <section className="space-y-1">
          <h2 className="font-medium text-foreground">Support contact</h2>
          <p>
            {support
              ? `For privacy, data removal, or account questions, contact: ${support}`
              : "Support contact details will be published here before public registration opens."}
          </p>
        </section>

        <div className="pt-2">
          <Link href="/" className="text-foreground underline underline-offset-4">
            Back to sign in
          </Link>
        </div>
      </div>
    </AccountFrame>
  );
}
