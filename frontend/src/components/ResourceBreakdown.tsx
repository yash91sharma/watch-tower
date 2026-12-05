// Live Top-5 app resource breakdown (+ Other + VM overhead) with CPU, Memory and Disk I/O tabs.
import { Tabs } from "radix-ui";
import { Link } from "react-router";

import type { Breakdown, BreakdownSlice } from "@/api/types";

const METRIC_TABS: { key: keyof Breakdown; label: string }[] = [
  { key: "cpu", label: "CPU" },
  { key: "memory", label: "Memory" },
  { key: "disk_io", label: "Disk I/O" },
];

function sliceColorVar(slice: BreakdownSlice, index: number): string {
  if (slice.kind === "other") return "var(--series-6)";
  if (slice.kind === "overhead") return "var(--series-7)";
  return `var(--series-${String((index % 5) + 1)})`;
}

export function ResourceBreakdown({ breakdown }: { breakdown: Breakdown }) {
  return (
    <div className="rounded-xl border bg-card p-3 shadow-xs">
      <Tabs.Root defaultValue="cpu" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2">
          <h3 className="text-sm font-medium">Top apps now</h3>
          <Tabs.List aria-label="Resource breakdown metric" className="flex shrink-0 items-center gap-1 overflow-x-auto">
            {METRIC_TABS.map((tab) => (
              <Tabs.Trigger
                key={tab.key}
                value={tab.key}
                className="relative shrink-0 rounded-md px-2.5 py-1 text-xs font-medium text-muted-foreground hover:text-foreground data-[state=active]:text-foreground data-[state=active]:after:absolute data-[state=active]:after:inset-x-1 data-[state=active]:after:bottom-0 data-[state=active]:after:border-b-2 data-[state=active]:after:border-primary"
              >
                {tab.label}
              </Tabs.Trigger>
            ))}
          </Tabs.List>
        </div>
        {METRIC_TABS.map((tab) => (
          <Tabs.Content key={tab.key} value={tab.key} className="space-y-3">
            <SliceList slices={breakdown[tab.key]} metricLabel={tab.label} />
          </Tabs.Content>
        ))}
        <p className="text-xs text-muted-foreground">
          Load is VM-wide; CPU and Disk I/O show which apps drive it.
        </p>
      </Tabs.Root>
    </div>
  );
}

function SliceList({ slices, metricLabel }: { slices: BreakdownSlice[]; metricLabel: string }) {
  if (slices.length === 0) {
    return <p className="text-xs text-muted-foreground">No {metricLabel} usage values yet.</p>;
  }
  return (
    <>
      <div
        role="img"
        aria-label={`${metricLabel} share by app`}
        className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted"
      >
        {slices.map((slice, index) => (
          <div
            key={slice.key}
            title={`${slice.label}: ${slice.value_label} (${String(slice.share_percent)}%)`}
            style={{
              width: `${String(slice.share_percent)}%`,
              backgroundColor: sliceColorVar(slice, index),
            }}
          />
        ))}
      </div>
      <ul className="grid gap-1.5 text-xs sm:grid-cols-2">
        {slices.map((slice, index) => (
          <li key={slice.key} className="flex items-center justify-between gap-2">
            <span className="flex min-w-0 items-center gap-2">
              <span
                aria-hidden
                className="size-2.5 shrink-0 rounded-full"
                style={{ backgroundColor: sliceColorVar(slice, index) }}
              />
              {slice.path ? (
                <Link to={slice.path} className="truncate font-medium underline underline-offset-4">
                  {slice.label}
                </Link>
              ) : (
                <span className="truncate text-muted-foreground">{slice.label}</span>
              )}
            </span>
            <span className="shrink-0 text-muted-foreground">
              {slice.value_label} ({String(slice.share_percent)}%)
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}
