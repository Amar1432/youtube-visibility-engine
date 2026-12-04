"use client";

import { useState } from "react";
import { applyColorScheme } from "@/components/app-shell";
import { Badge, Button, Card } from "@/components/ui";

export default function SettingsPage() {
  const [scheme, setScheme] = useState<"system" | "light" | "dark">(() => {
    if (typeof window === "undefined") return "system";
    try {
      const saved = localStorage.getItem("color-scheme");
      if (saved === "light" || saved === "dark") return saved;
    } catch {
      // ignore
    }
    return "system";
  });

  function selectScheme(next: "system" | "light" | "dark") {
    setScheme(next);
    applyColorScheme(next);
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
        <p className="text-sm text-muted">
          YouTube publishing connection and appearance preferences.
        </p>
      </div>

      <Card className="p-5 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="font-semibold">YouTube Publishing Account</h2>
            <p className="text-sm text-muted">
              Monitoring and draft review work without OAuth. Publishing starts
              disabled and will be enabled in Milestone 5.
            </p>
          </div>
          <Badge>Disconnected</Badge>
        </div>
      </Card>

      <Card className="p-5 space-y-3">
        <h2 className="font-semibold">Appearance</h2>
        <p className="text-sm text-muted">
          Choose system preference or pin light/dark mode.
        </p>
        <div className="flex flex-wrap gap-2">
          {(["system", "light", "dark"] as const).map((option) => (
            <Button
              key={option}
              variant={scheme === option ? "primary" : "outline"}
              onClick={() => selectScheme(option)}
            >
              {option.charAt(0).toUpperCase() + option.slice(1)}
            </Button>
          ))}
        </div>
      </Card>
    </div>
  );
}
