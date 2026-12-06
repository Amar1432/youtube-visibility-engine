"use client";

import { useEffect, useState } from "react";
import { Analytics, apiFetch } from "@/lib/api";
import { AutomationSettingsCard } from "@/components/automation-settings-card";
import { Button, Card } from "@/components/ui";

const PERIODS: Array<{ value: "day" | "week" | "month"; label: string }> = [
  { value: "day", label: "Today" },
  { value: "week", label: "This week" },
  { value: "month", label: "This month" },
];

export default function DashboardPage() {
  const [period, setPeriod] = useState<"day" | "week" | "month">("day");
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    apiFetch<Analytics>(`/api/analytics?period=${period}`)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || "Failed to load analytics");
      });
    return () => {
      cancelled = true;
    };
  }, [period]);

  const cards = [
    {
      label: "Active subscriptions",
      value: data?.active_subscriptions ?? "—",
      hint: "Live WebSub channels",
    },
    {
      label: "Videos detected",
      value: data?.videos_detected ?? "—",
      hint: "Asia/Kolkata boundary",
    },
    {
      label: "Comments generated",
      value: data?.comments_generated ?? "—",
      hint: "By creation timestamp",
    },
    {
      label: "Comments approved",
      value: data?.comments_approved ?? "—",
      hint: "Retained after posting",
    },
    {
      label: "Comments posted",
      value: data?.comments_posted ?? "—",
      hint: "Confirmed YouTube writes",
    },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Dashboard</h1>
          <p className="text-[13px] text-muted">
            Monitoring and review summary (Asia/Kolkata calendar boundaries).
          </p>
        </div>
        <div className="flex gap-1.5">
          {PERIODS.map((p) => (
            <Button
              key={p.value}
              size="sm"
              variant={period === p.value ? "primary" : "outline"}
              onClick={() => setPeriod(p.value)}
            >
              {p.label}
            </Button>
          ))}
        </div>
      </div>

      {error && (
        <Card className="border-red-500/40 p-3.5 text-[13px] text-red-600 dark:text-red-400">
          {error}
        </Card>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {cards.map((item) => (
          <Card key={item.label} className="p-4">
            <p className="text-[11px] font-medium uppercase tracking-wider text-muted">
              {item.label}
            </p>
            <p className="mt-1.5 text-2xl font-semibold tabular-nums">
              {item.value}
            </p>
            <p className="mt-0.5 text-xs text-muted">{item.hint}</p>
          </Card>
        ))}
      </div>

      <AutomationSettingsCard />
    </div>
  );
}
