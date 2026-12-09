// Live Top-5 app resource breakdown (+ Other + VM overhead) with CPU, Memory and Disk I/O tabs.
import { useId, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router";

import type { Breakdown, BreakdownSlice } from "@/api/types";
import { seriesColorVar } from "@/lib/ticks";

const TABS: readonly { key: keyof Breakdown; label: string }[] = [
  { key: "cpu", label: "CPU" },
  { key: "memory", label: "Memory" },
  { key: "disk_io", label: "Disk I/O" },
];
const TAB_LABELS: Record<keyof Breakdown, string> = { cpu: "CPU", memory: "Memory", disk_io: "Disk I/O" };

function sliceColor(slice: BreakdownSlice, index: number): string {
  return `var(${seriesColorVar(slice.kind, index)})`;
}

export function ResourceBreakdown({ breakdown }: { breakdown: Breakdown }) {
  const baseId = useId();
  const [active, setActive] = useState<keyof Breakdown>("cpu");
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  function onTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next = {
      ArrowRight: (index + 1) % TABS.length,
      ArrowLeft: (index - 1 + TABS.length) % TABS.length,
      Home: 0,
      End: TABS.length - 1,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const target = TABS[next];
    if (target) setActive(target.key);
    tabRefs.current[next]?.focus();
  }

  return (
    <div className="space-y-3 rounded-xl border bg-card p-3 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2">
        <h3 className="text-sm font-medium">Top apps now</h3>
        <div role="tablist" aria-label="Resource breakdown metric" className="flex shrink-0 items-center gap-1 overflow-x-auto">
          {TABS.map((tab, index) => {
            const selected = tab.key === active;
            return (
              <button
                key={tab.key}
                ref={(node) => {
                  tabRefs.current[index] = node;
                }}
                id={`${baseId}-tab-${tab.key}`}
                type="button"
                role="tab"
                aria-selected={selected}
                aria-controls={`${baseId}-panel-${tab.key}`}
                tabIndex={selected ? 0 : -1}
                onClick={() => {
                  setActive(tab.key);
                }}
                onKeyDown={(event) => {
                  onTabKeyDown(event, index);
                }}
                className="relative shrink-0 rounded-md px-2.5 py-1 text-xs font-medium text-muted-foreground hover:text-foreground aria-selected:text-foreground aria-selected:after:absolute aria-selected:after:inset-x-1 aria-selected:after:bottom-0 aria-selected:after:border-b-2 aria-selected:after:border-primary"
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>
      <div id={`${baseId}-panel-${active}`} role="tabpanel" aria-labelledby={`${baseId}-tab-${active}`} className="space-y-3">
        <SliceList slices={breakdown[active]} metricLabel={TAB_LABELS[active]} />
      </div>
      <p className="text-xs text-muted-foreground">
        Load is VM-wide; CPU and Disk I/O show which apps drive it.
      </p>
    </div>
  );
}

function SliceList({ slices, metricLabel }: { slices: BreakdownSlice[]; metricLabel: string }) {
  if (slices.length === 0) {
    return <p className="text-xs text-muted-foreground">No {metricLabel} usage values yet.</p>;
  }
  return (
    <>
      <div role="img" aria-label={`${metricLabel} share by app`} className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted">
        {slices.map((slice, index) => (
          <div
            key={slice.key}
            title={`${slice.label}: ${slice.value_label} (${String(slice.share_percent)}%)`}
            style={{ width: `${String(slice.share_percent)}%`, backgroundColor: sliceColor(slice, index) }}
          />
        ))}
      </div>
      <ul className="grid gap-1.5 text-xs sm:grid-cols-2">
        {slices.map((slice, index) => (
          <li key={slice.key} className="flex items-center justify-between gap-2">
            <span className="flex min-w-0 items-center gap-2">
              <span aria-hidden className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: sliceColor(slice, index) }} />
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
