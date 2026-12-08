import { Lock, Play, Radio, ShieldCheck, Sparkles } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui";

export function AccountFrame({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <main className="grid min-h-svh grid-cols-1 bg-background lg:grid-cols-2">
      <section
        aria-label="Product overview"
        className="relative hidden flex-col justify-between overflow-hidden border-r border-border bg-surface p-8 lg:flex xl:p-12"
        style={{
          backgroundImage:
            "radial-gradient(color-mix(in srgb, var(--fg-muted) 18%, transparent) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      >
        <Link
          href="/welcome"
          className="flex w-fit items-center gap-2.5 text-[15px] font-semibold tracking-tight text-foreground"
        >
          <span className="grid size-7 shrink-0 place-items-center rounded-md bg-red-600 text-white">
            <Play aria-hidden="true" className="size-3.5 fill-current" />
          </span>
          YouTube Visibility Engine
        </Link>

        <div className="my-auto max-w-md space-y-6 py-10">
          <h2 className="text-2xl font-semibold leading-tight tracking-tight text-foreground text-balance">
            Thoughtful YouTube engagement, reviewed by you.
          </h2>

          <ul className="space-y-4">
            <li className="flex items-start gap-3">
              <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-md border border-border bg-surface-muted text-foreground">
                <Radio aria-hidden="true" className="size-4" />
              </span>
              <div className="space-y-0.5">
                <p className="text-sm font-medium text-foreground">
                  Live WebSub channel monitoring
                </p>
                <p className="text-[13px] leading-relaxed text-muted">
                  Detect new uploads automatically as followed channels publish.
                </p>
              </div>
            </li>

            <li className="flex items-start gap-3">
              <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-md border border-border bg-surface-muted text-foreground">
                <Sparkles aria-hidden="true" className="size-4" />
              </span>
              <div className="space-y-0.5">
                <p className="text-sm font-medium text-foreground">
                  Ranked AI comment alternatives with score estimates
                </p>
                <p className="text-[13px] leading-relaxed text-muted">
                  Compare distinct comment angles before choosing what fits best.
                </p>
              </div>
            </li>

            <li className="flex items-start gap-3">
              <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-md border border-border bg-surface-muted text-foreground">
                <ShieldCheck aria-hidden="true" className="size-4" />
              </span>
              <div className="space-y-0.5">
                <p className="text-sm font-medium text-foreground">
                  Explicit confirmation before any YouTube publish
                </p>
                <p className="text-[13px] leading-relaxed text-muted">
                  Nothing posts to your channel without a manual publish action.
                </p>
              </div>
            </li>
          </ul>
        </div>

        <div>
          <Badge className="gap-1.5 rounded-full px-2.5 py-1">
            <Lock aria-hidden="true" className="size-3.5 text-emerald-500" />
            Isolated workspaces · Encrypted OAuth &amp; Telegram tokens
          </Badge>
        </div>
      </section>

      <section className="flex flex-col items-center justify-center p-5 sm:p-10">
        <Link
          href="/welcome"
          className="mb-6 flex items-center gap-2.5 text-[15px] font-semibold tracking-tight text-foreground lg:hidden"
        >
          <span className="grid size-7 shrink-0 place-items-center rounded-md bg-red-600 text-white">
            <Play aria-hidden="true" className="size-3.5 fill-current" />
          </span>
          YouTube Visibility Engine
        </Link>

        <div className="w-full max-w-md rounded-xl border border-border bg-surface px-5 py-6 shadow-xs sm:p-7">
          <h1 id="account-title" className="text-xl font-semibold tracking-tight sm:text-2xl">
            {title}
          </h1>
          {description && (
            <p className="mt-1.5 text-[13px] leading-relaxed text-muted">{description}</p>
          )}
          <div className="mt-5">{children}</div>
          <p className="mt-5 border-t border-border pt-3.5 text-xs text-muted">
            <Link href="/privacy" className="underline underline-offset-4 hover:text-foreground">
              Privacy, retention &amp; support
            </Link>
          </p>
        </div>
      </section>
    </main>
  );
}
