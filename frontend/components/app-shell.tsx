"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3,
  LayoutDashboard,
  ListVideo,
  LogOut,
  Menu,
  MessageSquareText,
  Moon,
  Radio,
  Settings,
  Shield,
  ListChecks,
  Sun,
  X,
} from "lucide-react";
import { apiFetch, User } from "@/lib/api";
import { Button } from "@/components/ui";
import { AccountFrame } from "@/components/account-frame";
import { SignInForm } from "@/components/sign-in-form";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/channels", label: "Channels", icon: Radio },
  { href: "/videos", label: "Videos", icon: ListVideo },
  { href: "/queue", label: "Approval Queue", icon: MessageSquareText },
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
          New here? <Link href="/register" className="text-foreground underline underline-offset-4">Create an account</Link>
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

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between p-3">
      <div>
        <div className="flex items-center justify-between px-2.5 py-1.5">
          <span className="text-[13px] font-semibold tracking-tight">
            Visibility Engine
          </span>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="rounded-md p-1 text-muted hover:bg-surface-muted hover:text-foreground md:hidden"
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <nav className="mt-3 space-y-0.5">
          {items.map(({ href, label, icon: Icon }) => {
            const active =
              href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                onClick={() => setMobileOpen(false)}
                className={cn(
                  "flex items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors",
                  active
                    ? "bg-primary text-primary-foreground"
                    : "text-muted hover:bg-surface-muted hover:text-foreground",
                )}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {label}
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="space-y-2 border-t border-border pt-3">
        <div className="flex items-center justify-between px-2 text-xs text-muted">
          <span className="truncate">Signed in as {user.username}</span>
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
          className="w-full justify-start"
          onClick={handleLogout}
        >
          <LogOut className="h-3.5 w-3.5" />
          Sign out
        </Button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <header className="flex items-center justify-between border-b border-border bg-surface px-4 py-2.5 md:hidden">
        <span className="text-[13px] font-semibold">Visibility Engine</span>
        <button
          type="button"
          onClick={() => setMobileOpen(true)}
          className="inline-flex size-8 items-center justify-center rounded-md text-muted hover:bg-surface-muted"
          aria-label="Open navigation"
        >
          <Menu className="h-4 w-4" />
        </button>
      </header>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div
            className="fixed inset-0 bg-black/50"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-10 w-60 border-r border-border bg-surface">
            {sidebarContent}
          </aside>
        </div>
      )}

      <aside className="hidden w-56 shrink-0 border-r border-border bg-surface md:block">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      <main className="flex-1 p-4 md:p-6">
        <div className="mx-auto max-w-5xl">{children}</div>
      </main>
    </div>
  );
}
