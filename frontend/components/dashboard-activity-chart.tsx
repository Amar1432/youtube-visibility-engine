"use client";

import { useMemo, useState } from "react";
import { Card } from "@/components/ui";
import { CommentReportItem } from "@/lib/api";

interface Bucket {
  label: string;
  generated: number;
  approved: number;
  published: number;
}

function getKolkataParts(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    day: "2-digit",
    weekday: "short",
    hour12: false,
  }).formatToParts(date);
  const map = new Map(parts.map((p) => [p.type, p.value]));
  return {
    hour: Number(map.get("hour") ?? 0),
    day: Number(map.get("day") ?? 1),
    weekday: map.get("weekday") ?? "Mon",
  };
}

function buildBuckets(
  items: CommentReportItem[],
  period: "day" | "week" | "month",
): Bucket[] {
  if (period === "day") {
    const labels = [
      "12 AM",
      "3 AM",
      "6 AM",
      "9 AM",
      "12 PM",
      "3 PM",
      "6 PM",
      "9 PM",
    ];
    const buckets: Bucket[] = labels.map((label) => ({
      label,
      generated: 0,
      approved: 0,
      published: 0,
    }));
    const add = (iso: string | null, field: "generated" | "approved" | "published") => {
      if (!iso) return;
      const parts = getKolkataParts(iso);
      if (!parts) return;
      const idx = Math.max(0, Math.min(7, Math.floor(parts.hour / 3)));
      buckets[idx][field] += 1;
    };
    for (const item of items) {
      add(item.created_at, "generated");
      add(item.approved_at, "approved");
      add(item.posted_at, "published");
    }
    return buckets;
  }

  if (period === "week") {
    const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const buckets: Bucket[] = days.map((label) => ({
      label,
      generated: 0,
      approved: 0,
      published: 0,
    }));
    const add = (iso: string | null, field: "generated" | "approved" | "published") => {
      if (!iso) return;
      const parts = getKolkataParts(iso);
      if (!parts) return;
      const idx = days.indexOf(parts.weekday);
      if (idx >= 0) buckets[idx][field] += 1;
    };
    for (const item of items) {
      add(item.created_at, "generated");
      add(item.approved_at, "approved");
      add(item.posted_at, "published");
    }
    return buckets;
  }

  const labels = ["1–5", "6–10", "11–15", "16–20", "21–25", "26+"];
  const buckets: Bucket[] = labels.map((label) => ({
    label,
    generated: 0,
    approved: 0,
    published: 0,
  }));
  const add = (iso: string | null, field: "generated" | "approved" | "published") => {
    if (!iso) return;
    const parts = getKolkataParts(iso);
    if (!parts) return;
    const idx = Math.max(0, Math.min(5, Math.floor((parts.day - 1) / 5)));
    buckets[idx][field] += 1;
  };
  for (const item of items) {
    add(item.created_at, "generated");
    add(item.approved_at, "approved");
    add(item.posted_at, "published");
  }
  return buckets;
}

function buildSmoothPath(points: Array<{ x: number; y: number }>): string {
  if (points.length === 0) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  let d = `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[i];
    const p1 = points[i + 1];
    const cx = ((p0.x + p1.x) / 2).toFixed(2);
    d += ` C ${cx} ${p0.y.toFixed(2)}, ${cx} ${p1.y.toFixed(2)}, ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`;
  }
  return d;
}

export function DashboardActivityChart({
  items,
  period,
  totals,
}: {
  items: CommentReportItem[];
  period: "day" | "week" | "month";
  totals: { generated: number; approved: number; published: number };
}) {
  const buckets = useMemo(() => buildBuckets(items, period), [items, period]);
  const defaultFocus = useMemo(() => {
    for (let i = buckets.length - 1; i >= 0; i -= 1) {
      if (buckets[i].generated > 0 || buckets[i].approved > 0 || buckets[i].published > 0) {
        return i;
      }
    }
    return Math.floor(buckets.length / 2);
  }, [buckets]);

  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const activeIdx = hoveredIdx ?? defaultFocus;

  const width = 640;
  const height = 210;
  const padX = 22;
  const padTop = 18;
  const padBottom = 28;
  const plotW = width - padX * 2;
  const plotH = height - padTop - padBottom;

  const maxVal = Math.max(
    1,
    ...buckets.flatMap((b) => [b.generated, b.approved, b.published]),
  );

  const mapSeries = (key: "generated" | "approved" | "published") =>
    buckets.map((bucket, idx) => {
      const x =
        buckets.length <= 1
          ? padX + plotW / 2
          : padX + (idx / (buckets.length - 1)) * plotW;
      const y = padTop + plotH - (bucket[key] / maxVal) * plotH;
      return { x, y, value: bucket[key] };
    });

  const genPts = mapSeries("generated");
  const appPts = mapSeries("approved");
  const pubPts = mapSeries("published");

  const genPath = buildSmoothPath(genPts);
  const appPath = buildSmoothPath(appPts);
  const pubPath = buildSmoothPath(pubPts);

  const baselineY = padTop + plotH;
  const genArea =
    genPts.length > 0
      ? `${genPath} L ${genPts[genPts.length - 1].x.toFixed(2)} ${baselineY} L ${genPts[0].x.toFixed(2)} ${baselineY} Z`
      : "";
  const appArea =
    appPts.length > 0
      ? `${appPath} L ${appPts[appPts.length - 1].x.toFixed(2)} ${baselineY} L ${appPts[0].x.toFixed(2)} ${baselineY} Z`
      : "";

  const activeBucket = buckets[activeIdx];
  const activeX = genPts[activeIdx]?.x ?? padX;

  return (
    <Card className="p-4 space-y-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-sm font-semibold">
            Activity Overview (Drafts vs Publications)
          </h2>
          <div className="mt-1 flex flex-wrap items-center gap-4 text-xs text-muted">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-purple-500" />
              Generated Drafts ({totals.generated})
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-blue-500" />
              Approved ({totals.approved})
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              Published ({totals.published})
            </span>
          </div>
        </div>
        {activeBucket && (
          <div className="rounded-md border border-border bg-surface-muted/60 px-2.5 py-1 text-xs text-muted">
            <span className="font-medium text-foreground">{activeBucket.label}:</span>{" "}
            {activeBucket.generated} generated · {activeBucket.approved} approved ·{" "}
            {activeBucket.published} published
          </div>
        )}
      </div>

      <div className="relative w-full">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-52 w-full overflow-visible"
          role="img"
          aria-label="Draft generation, approval, and publishing activity chart"
          onMouseLeave={() => setHoveredIdx(null)}
        >
          <defs>
            <linearGradient id="genGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#a855f7" stopOpacity="0.24" />
              <stop offset="100%" stopColor="#a855f7" stopOpacity="0" />
            </linearGradient>
            <linearGradient id="appGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.2" />
              <stop offset="100%" stopColor="#3b82f6" stopOpacity="0" />
            </linearGradient>
          </defs>

          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padTop + plotH * t;
            return (
              <line
                key={t}
                x1={padX}
                x2={width - padX}
                y1={y}
                y2={y}
                stroke="currentColor"
                strokeDasharray="3 3"
                className="text-border"
                strokeWidth="1"
              />
            );
          })}

          {genArea && <path d={genArea} fill="url(#genGrad)" />}
          {appArea && <path d={appArea} fill="url(#appGrad)" />}

          {genPath && (
            <path d={genPath} fill="none" stroke="#a855f7" strokeWidth="2" />
          )}
          {appPath && (
            <path d={appPath} fill="none" stroke="#3b82f6" strokeWidth="2" />
          )}
          {pubPath && (
            <path d={pubPath} fill="none" stroke="#10b981" strokeWidth="2" />
          )}

          <line
            x1={activeX}
            x2={activeX}
            y1={padTop}
            y2={baselineY}
            stroke="currentColor"
            strokeDasharray="3 3"
            className="text-muted/50"
            strokeWidth="1"
          />

          {genPts[activeIdx] && (
            <circle
              cx={genPts[activeIdx].x}
              cy={genPts[activeIdx].y}
              r="4"
              fill="#a855f7"
              stroke="var(--surface)"
              strokeWidth="2"
            />
          )}
          {appPts[activeIdx] && (
            <circle
              cx={appPts[activeIdx].x}
              cy={appPts[activeIdx].y}
              r="4"
              fill="#3b82f6"
              stroke="var(--surface)"
              strokeWidth="2"
            />
          )}
          {pubPts[activeIdx] && (
            <circle
              cx={pubPts[activeIdx].x}
              cy={pubPts[activeIdx].y}
              r="4"
              fill="#10b981"
              stroke="var(--surface)"
              strokeWidth="2"
            />
          )}

          {buckets.map((bucket, idx) => {
            const x = genPts[idx]?.x ?? padX;
            const slotW = plotW / Math.max(1, buckets.length);
            return (
              <g key={bucket.label}>
                <text
                  x={x}
                  y={height - 6}
                  textAnchor="middle"
                  className="fill-muted text-[10px]"
                >
                  {bucket.label}
                </text>
                <rect
                  x={x - slotW / 2}
                  y={padTop}
                  width={slotW}
                  height={plotH + padBottom}
                  fill="transparent"
                  onMouseEnter={() => setHoveredIdx(idx)}
                />
              </g>
            );
          })}
        </svg>
      </div>
    </Card>
  );
}
