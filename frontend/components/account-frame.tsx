import { Play } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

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
    <main className="mx-auto grid min-h-svh max-w-5xl content-center gap-8 px-5 py-10 sm:px-10 md:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)] md:items-center md:gap-12">
      <Link
        href="/"
        className="flex w-fit items-center gap-3 font-semibold tracking-tight md:self-start"
      >
        <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-red-600 text-white">
          <Play aria-hidden="true" className="size-4 fill-current" />
        </span>
        YouTube Visibility Engine
      </Link>
      <section
        aria-labelledby="account-title"
        className="rounded-xl border border-border bg-surface px-5 py-6 shadow-xs sm:p-7"
      >
        <h1 id="account-title" className="text-xl font-semibold tracking-tight sm:text-2xl">
          {title}
        </h1>
        {description && <p className="mt-1.5 text-[13px] leading-relaxed text-muted">{description}</p>}
        <div className="mt-5">{children}</div>
        <p className="mt-5 border-t border-border pt-3.5 text-xs text-muted">
          <Link href="/privacy" className="underline underline-offset-4">
            Privacy, retention &amp; support
          </Link>
        </p>
      </section>
    </main>
  );
}
