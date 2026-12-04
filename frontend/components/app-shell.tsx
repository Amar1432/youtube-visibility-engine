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
  Sun,
  X,
} from "lucide-react";
import { ApiError, apiFetch, User } from "@/lib/api";
import { Button, Card, Input } from "@/components/ui";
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

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [user, setUser] = useState<User | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [mobileOpen, setMobileOpen] = useState(false);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [loggingIn, setLoggingIn] = useState(false);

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

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    setLoginError(null);
    setLoggingIn(true);
    try {
      const res = await apiFetch<User>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      setUser(res);
      setPassword("");
    } catch (err) {
      setLoginError(err instanceof ApiError ? err.message : "Sign in failed");
    } finally {
      setLoggingIn(false);
    }
  }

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
      <div className="flex min-h-screen items-center justify-center p-4">
        <Card className="w-full max-w-sm p-6">
          <h1 className="text-lg font-semibold">YouTube Visibility Engine</h1>
          <p className="mt-1 text-sm text-muted">
            Sign in with your private admin account.
          </p>
          <form onSubmit={handleLogin} className="mt-5 space-y-4">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted">
                Username
              </label>
              <Input
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted">
                Password
              </label>
              <Input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            {loginError && (
              <p className="text-sm text-red-600 dark:text-red-400">{loginError}</p>
            )}
            <Button type="submit" className="w-full" disabled={loggingIn}>
              {loggingIn ? "Signing in..." : "Sign in"}
            </Button>
          </form>
        </Card>
      </div>
    );
  }

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between p-4">
      <div>
        <div className="flex items-center justify-between px-2 py-2">
          <span className="text-sm font-semibold tracking-tight">
            Visibility Engine
          </span>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="rounded-md p-1 text-muted md:hidden"
            aria-label="Close navigation"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <nav className="mt-4 space-y-1">
          {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const active =
              href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                onClick={() => setMobileOpen(false)}
                className={cn(
                  "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                  active
                    ? "bg-primary text-primary-foreground"
                    : "text-muted hover:bg-surface-muted hover:text-foreground",
                )}
              >
                <Icon className="h-4 w-4" />
                {label}
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="space-y-2 border-t border-border pt-4">
        <div className="flex items-center justify-between px-2 text-xs text-muted">
          <span>Signed in as {user.username}</span>
          <button
            type="button"
            onClick={toggleQuickTheme}
            className="rounded-md p-1.5 hover:bg-surface-muted hover:text-foreground"
            aria-label="Toggle color scheme"
          >
            <Sun className="hidden h-4 w-4 dark:block" />
            <Moon className="block h-4 w-4 dark:hidden" />
          </button>
        </div>
        <Button
          variant="outline"
          className="w-full justify-start"
          onClick={handleLogout}
        >
          <LogOut className="h-4 w-4" />
          Sign out
        </Button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <header className="flex items-center justify-between border-b border-border bg-surface px-4 py-3 md:hidden">
        <span className="text-sm font-semibold">Visibility Engine</span>
        <button
          type="button"
          onClick={() => setMobileOpen(true)}
          className="rounded-md p-1.5 text-muted hover:bg-surface-muted"
          aria-label="Open navigation"
        >
          <Menu className="h-5 w-5" />
        </button>
      </header>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div
            className="fixed inset-0 bg-black/50"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-10 w-64 border-r border-border bg-surface">
            {sidebarContent}
          </aside>
        </div>
      )}

      <aside className="hidden w-60 shrink-0 border-r border-border bg-surface md:block">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      <main className="flex-1 p-4 md:p-8">
        <div className="mx-auto max-w-5xl">{children}</div>
      </main>
    </div>
  );
}
