"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3,
  Inbox,
  LayoutDashboard,
  ListChecks,
  ListVideo,
  LogOut,
  Menu,
  MessageSquareText,
  Moon,
  Radio,
  Settings,
  Shield,
  Sun,
  X,
} from "lucide-react";
import {
  apiFetch,
  getSessionRenewalAtMs,
  INBOX_UPDATED_EVENT,
  InboxListResponse,
  refreshSession,
  SESSION_EXPIRED_EVENT,
  SESSION_UPDATED_EVENT,
  User,
} from "@/lib/api";
import { BrandLogo } from "@/components/brand-logo";
import { Button } from "@/components/ui";
import { AccountFrame } from "@/components/account-frame";
import { SignInForm } from "@/components/sign-in-form";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/channels", label: "Channels", icon: Radio },
  { href: "/videos", label: "Videos", icon: ListVideo },
  { href: "/queue", label: "Approval Queue", icon: MessageSquareText },
  { href: "/inbox", label: "Comment Inbox", icon: Inbox },
  { href: "/reports", label: "Reports", icon: BarChart3 },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function applyColorScheme(scheme: "light" | "dark" | "system") {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (scheme === "system") {
    try {
      localStorage.removeItem("color-scheme");
    } catch {
      // ignore
    }
    if (meta) meta.setAttribute("content", "light dark");
  } else {
    try {
      localStorage.setItem("color-scheme", scheme);
    } catch {
      // ignore
    }
    if (meta) meta.setAttribute("content", scheme);
  }
}

const PUBLIC_PAGES = new Set([
  "/welcome",
  "/register",
  "/verify-email",
  "/forgot-password",
  "/reset-password",
  "/privacy",
]);

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname().replace(/\/$/, "") || "/";
  if (PUBLIC_PAGES.has(pathname)) return children;
  return <PrivateShell pathname={pathname}>{children}</PrivateShell>;
}

function PrivateShell({ children, pathname }: { children: React.ReactNode; pathname: string }) {
  const [user, setUser] = useState<User | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [inboxUnreplied, setInboxUnreplied] = useState<number>(0);

  useEffect(() => {
    let cancelled = false;
    apiFetch<User>("/api/auth/me")
      .then((me) => {
        if (!cancelled) setUser(me);
      })
      .catch(() => {
        if (!cancelled) setUser(null);
      })
      .finally(() => {
        if (!cancelled) setCheckingAuth(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!user) {
      setInboxUnreplied(0);
      return;
    }
    let cancelled = false;
    apiFetch<InboxListResponse>("/api/inbox?limit=1")
      .then((res) => {
        if (!cancelled) setInboxUnreplied(res.summary.unreplied_count);
      })
      .catch(() => {
        // Ignore transient badge fetch errors
      });

    function handleInboxUpdated(event: Event) {
      const custom = event as CustomEvent<{ unrepliedCount?: number }>;
      if (typeof custom.detail?.unrepliedCount === "number") {
        setInboxUnreplied(custom.detail.unrepliedCount);
      } else {
        apiFetch<InboxListResponse>("/api/inbox?limit=1")
          .then((res) => {
            if (!cancelled) setInboxUnreplied(res.summary.unreplied_count);
          })
          .catch(() => {});
      }
    }

    window.addEventListener(INBOX_UPDATED_EVENT, handleInboxUpdated);
    return () => {
      cancelled = true;
      window.removeEventListener(INBOX_UPDATED_EVENT, handleInboxUpdated);
    };
  }, [user]);

  useEffect(() => {
    if (!user) return;
    let timerId: number | null = null;

    function clearTimer() {
      if (timerId !== null) {
        window.clearTimeout(timerId);
        timerId = null;
      }
    }

    function checkAndSchedule() {
      clearTimer();
      const renewAt = getSessionRenewalAtMs();
      if (renewAt === null) return;
      const delay = renewAt - Date.now();
      if (delay <= 0) {
        void refreshSession();
        return;
      }
      // Step in at most 1-hour increments to avoid 32-bit setTimeout overflow on long sessions.
      timerId = window.setTimeout(checkAndSchedule, Math.min(delay, 60 * 60 * 1000));
    }

    function handleFocusOrVisibility() {
      if (document.visibilityState === "visible") {
        checkAndSchedule();
      }
    }

    function handleSessionExpired() {
      clearTimer();
      setUser(null);
    }

    checkAndSchedule();
    window.addEventListener(SESSION_UPDATED_EVENT, checkAndSchedule);
    window.addEventListener(SESSION_EXPIRED_EVENT, handleSessionExpired);
    window.addEventListener("focus", handleFocusOrVisibility);
    document.addEventListener("visibilitychange", handleFocusOrVisibility);

    return () => {
      clearTimer();
      window.removeEventListener(SESSION_UPDATED_EVENT, checkAndSchedule);
      window.removeEventListener(SESSION_EXPIRED_EVENT, handleSessionExpired);
      window.removeEventListener("focus", handleFocusOrVisibility);
      document.removeEventListener("visibilitychange", handleFocusOrVisibility);
    };
  }, [user]);

  async function handleLogout() {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } finally {
      setUser(null);
    }
  }

  function toggleQuickTheme() {
    const isDarkNow =
      document
        .querySelector('meta[name="color-scheme"]')
        ?.getAttribute("content") === "dark" ||
      (!document
        .querySelector('meta[name="color-scheme"]')
        ?.getAttribute("content")
        ?.includes("light") &&
        window.matchMedia("(prefers-color-scheme: dark)").matches);
    const systemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const target = isDarkNow ? "light" : "dark";
    if ((target === "dark") === systemDark) {
      applyColorScheme("system");
    } else {
      applyColorScheme(target);
    }
  }

  if (checkingAuth) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-muted">
        Checking session...
      </div>
    );
  }

  if (!user) {
    return (
      <AccountFrame title="Sign in" description="Open your workspace to follow channels and review drafts.">
        <SignInForm onSignedIn={setUser} />
        <p className="mt-5 border-t border-border pt-5 text-sm text-muted">
          New here?{" "}
          <Link href="/register" className="text-foreground underline underline-offset-4">
            Create an account
          </Link>
        </p>
      </AccountFrame>
    );
  }

  const items = [
    ...NAV_ITEMS,
    ...(user.workspace_id === null
      ? []
      : [{ href: "/onboarding", label: "Workspace setup", icon: ListChecks }]),
    ...(user.is_superadmin ? [{ href: "/admin", label: "Admin", icon: Shield }] : []),
  ];

  const workspaceLabel =
    user.workspace_id === 1
      ? "Main Workspace"
      : user.workspace_id !== null
        ? `Workspace #${user.workspace_id}`
        : "Legacy Scope";

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between p-4">
      <div className="space-y-4">
        <div className="flex items-center justify-between px-1">
          <BrandLogo
            href="/"
            variant="banner"
            size={26}
            onClick={() => setMobileOpen(false)}
          />
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="rounded-md p-1 text-muted hover:bg-surface-muted hover:text-foreground md:hidden"
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex h-8 items-center gap-2 rounded-md border border-border bg-surface-muted/50 px-2.5 text-xs font-medium text-foreground">
          <span className="size-2 shrink-0 rounded-full bg-emerald-500" aria-hidden="true" />
          <span className="truncate">{workspaceLabel}</span>
        </div>

        <nav className="flex flex-col gap-1" aria-label="Workspace sections">
          {items.map(({ href, label, icon: Icon }) => {
            const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
            const showInboxCount = href === "/inbox" && inboxUnreplied > 0;
            return (
              <Link
                key={href}
                href={href}
                onClick={() => setMobileOpen(false)}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center justify-between gap-2 rounded-md px-2.5 py-2 text-[13px] font-medium transition-colors",
                  active
                    ? "bg-primary text-primary-foreground"
                    : "text-muted hover:bg-surface-muted hover:text-foreground",
                )}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="truncate">{label}</span>
                </span>
                {showInboxCount && (
                  <span
                    className={cn(
                      "inline-flex shrink-0 items-center justify-center rounded-full border px-1.5 py-0.5 font-mono text-[11px] leading-4 font-semibold tabular-nums",
                      active
                        ? "border-amber-600/35 bg-amber-400 text-zinc-950"
                        : "border-amber-500/30 bg-amber-500/15 text-amber-700 dark:text-amber-300",
                    )}
                  >
                    {inboxUnreplied}
                  </span>
                )}
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="space-y-2 border-t border-border pt-4">
        <div className="flex items-center justify-between px-1 text-xs text-muted">
          <span className="truncate">Signed in as {user.username || "member"}</span>
          <button
            type="button"
            onClick={toggleQuickTheme}
            className="inline-flex size-7 shrink-0 items-center justify-center rounded-md hover:bg-surface-muted hover:text-foreground"
            aria-label="Toggle color scheme"
          >
            <Sun className="hidden h-3.5 w-3.5 dark:block" />
            <Moon className="block h-3.5 w-3.5 dark:hidden" />
          </button>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-8 w-full justify-start"
          onClick={handleLogout}
        >
          <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
          Sign out
        </Button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <header className="flex items-center justify-between border-b border-border bg-surface px-4 py-3 md:hidden">
        <BrandLogo href="/" variant="banner" size={24} />
        <button
          type="button"
          onClick={() => setMobileOpen(true)}
          className="inline-flex size-8 items-center justify-center rounded-md border border-border bg-surface-muted/60 text-muted hover:bg-surface-muted hover:text-foreground"
          aria-label="Open navigation"
        >
          <Menu className="h-4 w-4" />
        </button>
      </header>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div className="fixed inset-0 bg-black/50" onClick={() => setMobileOpen(false)} />
          <aside className="relative z-10 w-60 border-r border-border bg-surface">
            {sidebarContent}
          </aside>
        </div>
      )}

      <aside className="hidden w-60 shrink-0 border-r border-border bg-surface md:block">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      <main className="min-w-0 flex-1 px-4 py-6 lg:px-8">
        <div className="mx-auto max-w-7xl">{children}</div>
      </main>
    </div>
  );
}
