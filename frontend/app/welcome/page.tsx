import Link from "next/link";
import {
  ArrowDown,
  ArrowRight,
  Check,
  Eye,
  MessageSquareText,
  Pencil,
  Play,
  Radio,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Badge, buttonVariants } from "@/components/ui";

const STEPS = [
  {
    num: "01",
    icon: Radio,
    title: "Follow the conversation",
    copy: "Choose the channels that matter to you. New uploads appear in your workspace as they’re detected.",
  },
  {
    num: "02",
    icon: Sparkles,
    title: "Find your words",
    copy: "Get context-aware comment suggestions, with different tones to help you find the right approach.",
  },
  {
    num: "03",
    icon: Eye,
    title: "Make it yours",
    copy: "Review, edit, regenerate or reject each draft. You decide what is worth saying.",
  },
];

export default function WelcomePage() {
  return (
    <div className="min-h-screen flex flex-col bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border bg-background/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
          <Link
            href="/welcome"
            className="inline-flex items-center gap-2 font-semibold tracking-tight"
            aria-label="Visibility Engine home"
          >
            <span className="flex size-7 items-center justify-center rounded-md bg-red-600 text-white">
              <Play className="size-3.5 fill-current" aria-hidden="true" />
            </span>
            <span className="text-[15px]">Visibility Engine</span>
          </Link>

          <nav className="flex items-center gap-2 sm:gap-3" aria-label="Main navigation">
            <a
              href="#how-it-works"
              className="hidden h-8 items-center rounded-md px-3 text-xs font-medium text-muted transition-colors hover:text-foreground sm:inline-flex"
            >
              How it works
            </a>
            <Link href="/" className={buttonVariants({ variant: "outline", size: "default" })}>
              Sign in
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
            <Link href="/register" className={buttonVariants({ variant: "primary", size: "default" })}>
              Create workspace
            </Link>
          </nav>
        </div>
      </header>

      <main className="flex-1">
        <section
          aria-label="Introduction"
          className="mx-auto max-w-6xl px-4 py-12 sm:px-6 lg:px-8 lg:py-20"
        >
          <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12 lg:gap-12">
            <div className="space-y-5 lg:col-span-6">
              <p className="text-[11px] font-medium uppercase tracking-widest text-red-600 dark:text-red-400">
                — A more thoughtful way to engage
              </p>
              <h1 className="text-[clamp(2.5rem,5.2vw,4rem)] font-semibold leading-[1.03] tracking-[-0.04em] text-balance">
                Be part of the <span className="text-red-600 dark:text-red-500">conversation.</span>
              </h1>
              <p className="max-w-lg text-[15px] leading-relaxed text-muted text-pretty">
                Follow the channels you care about, discover new videos, and create comments worth
                sharing. All in one calm workspace.
              </p>

              <div className="flex flex-wrap items-center gap-4 pt-1">
                <Link href="/" className={buttonVariants({ variant: "primary", size: "lg" })}>
                  Open your workspace
                  <ArrowRight className="size-4" aria-hidden="true" />
                </Link>
                <a
                  href="#how-it-works"
                  className="inline-flex h-9 items-center gap-1.5 px-2 text-[13px] font-medium text-foreground transition-opacity hover:opacity-75"
                >
                  Explore how it works
                  <ArrowDown className="size-3.5" aria-hidden="true" />
                </a>
              </div>

              <p className="flex items-center gap-2 pt-1 text-xs text-muted">
                <ShieldCheck className="size-4 shrink-0" aria-hidden="true" />
                You review every comment before it&apos;s published.
              </p>
            </div>

            <div className="lg:col-span-6" aria-label="Approval Queue workflow preview">
              <div className="rounded-xl border border-border bg-surface-muted p-3 sm:p-4">
                <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-950 p-4 text-zinc-50">
                  <div className="flex items-center justify-between border-b border-zinc-800 pb-2.5">
                    <div className="flex items-center gap-2">
                      <span className="flex size-5 items-center justify-center rounded bg-red-600 text-white">
                        <Play className="size-3 fill-current" aria-hidden="true" />
                      </span>
                      <span className="text-xs font-medium text-zinc-50">Visibility Engine</span>
                    </div>
                    <span className="text-xs text-zinc-400">Approval Queue</span>
                  </div>

                  <div className="flex items-center gap-3 rounded-md border border-zinc-800 bg-zinc-900 p-2.5">
                    <div
                      className="flex aspect-video w-16 shrink-0 items-center justify-center rounded border border-zinc-800 bg-zinc-800 text-zinc-400"
                      aria-hidden="true"
                    >
                      <Play className="size-4" />
                    </div>
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-zinc-50">
                        Deploying FastAPI on a 1 GB VM
                      </p>
                      <p className="truncate text-xs text-zinc-400">
                        Infra Deep Dives · 1,420 views
                      </p>
                    </div>
                  </div>

                  <div className="space-y-2.5 rounded-md border border-zinc-800 bg-zinc-900 p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="inline-flex rounded-full border border-zinc-700 bg-zinc-800 px-2 py-0.5 text-[11px] font-medium text-zinc-100">
                          Insightful
                        </span>
                        <span className="inline-flex rounded-full border border-amber-500/40 bg-amber-950/70 px-2 py-0.5 text-[11px] font-medium text-amber-300">
                          Pending Review
                        </span>
                      </div>

                      <div className="inline-flex items-center gap-1.5">
                        <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                          <circle
                            cx="10"
                            cy="10"
                            r="8"
                            fill="none"
                            stroke="#27272a"
                            strokeWidth="2.5"
                          />
                          <circle
                            cx="10"
                            cy="10"
                            r="8"
                            fill="none"
                            stroke="#f59e0b"
                            strokeWidth="2.5"
                            strokeDasharray="44 51"
                            strokeLinecap="round"
                            transform="rotate(-90 10 10)"
                          />
                        </svg>
                        <span className="font-mono text-xs text-zinc-100 tabular-nums">88/100</span>
                      </div>
                    </div>

                    <p className="text-[13px] leading-relaxed text-zinc-100">
                      “Pinning Postgres shared_buffers to 64MB makes a huge difference on 1 GB
                      nodes.”
                    </p>

                    <div className="flex items-center gap-1.5 pt-0.5">
                      <span className="inline-flex h-7 items-center gap-1 rounded-md bg-zinc-50 px-2.5 text-xs font-medium text-zinc-950">
                        <Check className="size-3.5" aria-hidden="true" />
                        Approve
                      </span>
                      <span className="inline-flex h-7 items-center gap-1 rounded-md border border-zinc-700 bg-zinc-800 px-2.5 text-xs font-medium text-zinc-100">
                        <Pencil className="size-3" aria-hidden="true" />
                        Edit
                      </span>
                    </div>
                  </div>

                  <p className="flex items-center gap-1.5 pt-1 text-xs text-zinc-400">
                    <Check className="size-3.5 text-emerald-500" aria-hidden="true" />
                    Your voice. Your decision.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section
          id="how-it-works"
          aria-label="How it works"
          className="border-y border-border bg-surface-muted/50 py-14 lg:py-20"
        >
          <div className="mx-auto grid max-w-6xl grid-cols-1 items-start gap-10 px-4 sm:px-6 lg:grid-cols-12 lg:gap-12 lg:px-8">
            <div className="space-y-2 lg:sticky lg:top-24 lg:col-span-5">
              <p className="text-[11px] font-medium uppercase tracking-widest text-red-600 dark:text-red-400">
                How it works
              </p>
              <h2 className="text-2xl font-semibold tracking-tight sm:text-3xl text-balance">
                More attention on what matters.
              </h2>
              <p className="max-w-sm text-[14px] leading-relaxed text-muted text-pretty">
                From a new upload to a considered response, keep the whole process in view.
              </p>
            </div>

            <div className="divide-y divide-border lg:col-span-7">
              {STEPS.map(({ num, icon: Icon, title, copy }) => (
                <div key={num} className="flex items-start gap-4 py-6 first:pt-0 last:pb-0">
                  <span
                    className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg border border-border bg-surface text-red-600 dark:text-red-400"
                    aria-hidden="true"
                  >
                    <Icon className="size-4" />
                  </span>
                  <div className="space-y-1.5">
                    <div className="flex items-center gap-2">
                      <Badge className="rounded-full px-2 font-mono tabular-nums">{num}</Badge>
                      <h3 className="text-[15px] font-semibold">{title}</h3>
                    </div>
                    <p className="text-[13px] leading-relaxed text-muted text-pretty">{copy}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section
          aria-label="Get started"
          className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8 lg:py-16"
        >
          <div className="flex flex-col justify-between gap-6 rounded-lg border border-border bg-surface p-6 md:flex-row md:items-center">
            <div className="max-w-xl space-y-2">
              <MessageSquareText
                className="size-5 text-red-600 dark:text-red-400"
                aria-hidden="true"
              />
              <h2 className="text-2xl font-semibold tracking-tight text-balance">
                Good conversations start with you.
              </h2>
              <p className="text-[13px] leading-relaxed text-muted text-pretty">
                Monitoring and drafting work without a YouTube connection. Publishing requires a
                separate confirmation from you.
              </p>
            </div>

            <Link
              href="/"
              className={`${buttonVariants({ variant: "primary", size: "lg" })} shrink-0`}
            >
              Open your workspace
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-border">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4 text-xs text-muted sm:px-6 lg:px-8">
          <span>Visibility Engine</span>
          <Link href="/privacy" className="hover:underline underline-offset-4">
            Privacy policy
          </Link>
        </div>
      </footer>
    </div>
  );
}
