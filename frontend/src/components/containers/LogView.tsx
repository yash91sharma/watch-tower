// A virtual list of log lines. Follow mode keeps the end in view. Scroll up or Pause stops it.
// The bar above the log shows "Live", or "Paused" and the number of new lines since the pause.
// Search: the matches of the query are marked, and the current match line is shown.
// Pretty: JSON object lines show formatted (rows have their own height).
// Colors: error and fatal lines are red, warnings amber (the API gives the level).
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { highlight, type LogLine, prettyJson } from "@/lib/logs";
import { cn, plural } from "@/lib/utils";

const ROW_HEIGHT = 20;

/** Count lines with id > pausedAfter in O(log N) because line ids always go up. */
function countAfter(lines: LogLine[], pausedAfter: number): number {
  let low = 0;
  let high = lines.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    const line = lines[mid];
    if (line !== undefined && line.id <= pausedAfter) low = mid + 1;
    else high = mid;
  }
  return lines.length - low;
}

export function LogView({
  lines,
  query = "",
  currentId = null,
  pretty = false,
}: {
  lines: LogLine[];
  query?: string;
  currentId?: number | null;
  pretty?: boolean;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  // null: follow. Else the id of the last line when the view paused, to count the new lines.
  const [pausedAfter, setPausedAfter] = useState<number | null>(null);
  const follow = pausedAfter === null;
  function setFollow(on: boolean) {
    if (on) setPausedAfter(null);
    else if (follow) setPausedAfter(lines.at(-1)?.id ?? -1);
  }
  const newLines = pausedAfter === null ? 0 : countAfter(lines, pausedAfter);
  // The build has no React Compiler, so its memoization warning does not apply.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: lines.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    getItemKey: (index) => lines[index]?.id ?? index,
    overscan: 20,
  });

  useLayoutEffect(() => {
    const element = scrollRef.current;
    // The browser limits scrollTop to the end.
    if (follow && element) element.scrollTop = element.scrollHeight;
  }, [follow, lines]);

  // Go to the current match (a new search, next or previous). This pauses follow.
  const showLine = useEffectEvent((id: number) => {
    const index = lines.findIndex((line) => line.id === id);
    if (index === -1) return;
    setFollow(false);
    virtualizer.scrollToIndex(index, { align: "center" });
  });
  useEffect(() => {
    if (currentId !== null) showLine(currentId);
  }, [currentId]);

  function onScroll() {
    const element = scrollRef.current;
    if (!element) return;
    // At the end: follow. Above the end (the user scrolled up): pause.
    setFollow(element.scrollTop + element.clientHeight >= element.scrollHeight - ROW_HEIGHT / 2);
  }

  return (
    <div className="overflow-hidden rounded-lg border">
      {/* A bar above the log, not on it: a button on the log covers the newest line. */}
      <div className="flex items-center justify-between gap-2 border-b bg-card px-2 py-1 text-xs">
        {follow ? (
          <span className="inline-flex items-center gap-1.5 font-medium text-success">
            <span aria-hidden className="size-2 animate-pulse rounded-full bg-success motion-reduce:animate-none" />
            Live
          </span>
        ) : (
          <span className="text-muted-foreground">
            {newLines > 0 ? `Paused · ${plural(newLines, "new line", "new lines")}` : "Paused"}
          </span>
        )}
        <Button
          size="xs"
          variant={follow ? "outline" : "default"}
          onClick={() => {
            setFollow(!follow);
          }}
        >
          {follow ? "Pause" : "Follow"}
        </Button>
      </div>
      <div
        ref={scrollRef}
        role="log"
        aria-label="Log lines"
        // A fast log must not flood screen readers.
        aria-live="off"
        tabIndex={0}
        onScroll={onScroll}
        className="h-[65svh] overflow-auto bg-muted/30 font-mono text-xs"
      >
        <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
          {virtualizer.getVirtualItems().map((item) => {
            const line = lines[item.index];
            if (!line) return null;
            return (
              <div
                key={item.key}
                data-index={item.index}
                ref={virtualizer.measureElement}
                className={cn(
                  "absolute top-0 left-0 w-full px-2 leading-5 break-all whitespace-pre-wrap",
                  item.index % 2 === 1 && "bg-muted/60",
                  (line.level === "error" || line.level === "fatal") && "text-destructive",
                  line.level === "warn" && "text-warning",
                  line.id === currentId && "bg-accent",
                )}
                style={{ transform: `translateY(${String(item.start)}px)` }}
              >
                {highlight(pretty ? prettyJson(line.text) : line.text, query).map((part, index) =>
                  part.match ? (
                    <mark key={index} className="rounded-sm bg-yellow-200 text-black">
                      {part.text}
                    </mark>
                  ) : (
                    part.text
                  ),
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
