// A virtual list of log records. Follow mode keeps the end in view. Scroll up or Pause stops it.
// Search: the matches of the query are marked, and the current match is shown. The search pauses follow until it ends.
import { useVirtualizer } from "@tanstack/react-virtual";
import { type ReactNode, useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";

import { LogBar } from "@/components/containers/LogBar";
import { LogRow } from "@/components/containers/LogRow";
import { hasMatch, type LogGroup } from "@/lib/logs";
import { isToday } from "@/lib/time";

const ROW_HEIGHT = 24;
// The room for the line above the first record. On a touch screen, its button has 40 px.
const START_HEIGHT = 48;
// Ask for older lines when the user is this near to the start (px).
const NEAR_START = 200;

/** Count the records with id > pausedAfter in O(log N) because line ids always go up. */
function countAfter(groups: LogGroup[], pausedAfter: number): number {
  let low = 0;
  let high = groups.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    const group = groups[mid];
    if (group !== undefined && group.line.id <= pausedAfter) low = mid + 1;
    else high = mid;
  }
  return groups.length - low;
}

/** The closed part of a record that has the match: the stack trace, or the details (the original line). */
function hiddenMatch({ line, more }: LogGroup, query: string): "trace" | "details" | null {
  if (more.some((part) => hasMatch(part.text, query))) return "trace";
  if (hasMatch(line.message, query) || hasMatch(line.summary, query)) return null;
  return hasMatch(line.text, query) ? "details" : null;
}

interface LogViewProps {
  groups: LogGroup[];
  legend?: ReactNode;
  /** False for a time window: no new lines come, so there is no "Live" and no Pause. */
  live?: boolean;
  query?: string;
  /** The id of the line of the current match. */
  currentId?: number | null;
  /** The text when there are no records. */
  emptyText?: string | null;
  /** The line above the first record, for example the button to load older lines. */
  start?: ReactNode;
  /** The user scrolls near the start. */
  onStart?: () => void;
  /** Connect again. Only for a log that stopped after an error. */
  onRetry?: () => void;
}

export function LogView({
  groups,
  legend,
  live = true,
  query = "",
  currentId = null,
  emptyText = null,
  start,
  onStart,
  onRetry,
}: LogViewProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const lastTop = useRef(0);
  // null: follow. Else the id of the last record when the view paused, to count the new ones.
  const [pausedAfter, setPausedAfter] = useState<number | null>(null);
  // The search paused follow, not the user: follow starts again when the search ends.
  const pausedBySearch = useRef(false);
  // The stack traces ("trace-1") and details ("details-1") that the user opened (true) or closed (false).
  const [toggled, setToggled] = useState<ReadonlyMap<string, boolean>>(new Map());
  const follow = pausedAfter === null;
  function setFollow(on: boolean) {
    if (on) {
      pausedBySearch.current = false;
      setPausedAfter(null);
    } else if (follow) setPausedAfter(groups.at(-1)?.line.id ?? -1);
  }
  const newRecords = pausedAfter === null ? 0 : countAfter(groups, pausedAfter);
  // The oldest record is the first one.
  const firstTime = groups[0]?.line.time ?? null;
  const showDate = firstTime !== null && !isToday(firstTime);
  // The build has no React Compiler, so its memoization warning does not apply.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: groups.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    getItemKey: (index) => groups[index]?.line.id ?? index,
    overscan: 20,
    paddingStart: start ? START_HEIGHT : 0,
    // Keep the rows in their place when older lines come above them, or old lines go.
    anchorTo: "end",
  });

  // The height changes with new records, and when a row with wrapped text gets its real height.
  const height = virtualizer.getTotalSize();
  useLayoutEffect(() => {
    const element = scrollRef.current;
    // The browser limits scrollTop to the end.
    if (follow && element) element.scrollTop = element.scrollHeight;
  }, [follow, groups, height]);

  // Go to the current match (a new search, next or previous). This pauses follow.
  const showRecord = useEffectEvent((id: number) => {
    const index = groups.findIndex((group) => group.line.id === id);
    if (index === -1) return;
    if (follow && live) pausedBySearch.current = true;
    setFollow(false);
    virtualizer.scrollToIndex(index, { align: "center" });
  });
  useEffect(() => {
    if (currentId !== null) showRecord(currentId);
  }, [currentId]);

  const endSearch = useEffectEvent(() => {
    if (pausedBySearch.current) setFollow(true);
  });
  useEffect(() => {
    if (query === "") endSearch();
  }, [query]);

  function toggle(key: string, open: boolean) {
    // Pause: in follow mode, the next line moves the opened row away.
    setFollow(false);
    setToggled(new Map(toggled).set(key, open));
  }

  function onScroll() {
    const element = scrollRef.current;
    if (!element) return;
    const top = element.scrollTop;
    const up = top < lastTop.current;
    lastTop.current = top;
    // At the end: follow, but not in a search, because new lines would move the match away. The user
    // scrolled up: pause. Not at the end, but not up: the rows became higher, so nothing changes.
    if (top + element.clientHeight >= element.scrollHeight - ROW_HEIGHT / 2) {
      if (query === "") setFollow(true);
    } else if (up) {
      setFollow(false);
      if (top < NEAR_START) onStart?.();
    }
  }

  return (
    <div className="overflow-hidden rounded-lg border max-md:flex max-md:grow max-md:flex-col">
      <LogBar
        legend={legend}
        live={live}
        follow={follow}
        newRecords={newRecords}
        onFollowChange={setFollow}
        onRetry={onRetry}
      />
      <div
        ref={scrollRef}
        role="log"
        aria-label="Log lines"
        // A fast log must not flood screen readers.
        aria-live="off"
        tabIndex={0}
        onScroll={onScroll}
        // On a phone, it takes the free height of the page (LogsPage), but not less than 16rem.
        className="h-[65svh] overflow-auto max-md:h-0 max-md:min-h-64 max-md:grow bg-card font-mono text-xs"
      >
        {groups.length === 0 && emptyText && <p className="p-3 font-sans text-sm text-muted-foreground">{emptyText}</p>}
        <div className="relative w-full" style={{ height }}>
          {start && (
            <div className="absolute inset-x-0 top-0 flex items-center justify-center gap-2 font-sans" style={{ height: START_HEIGHT }}>
              {start}
            </div>
          )}
          {virtualizer.getVirtualItems().map((item) => {
            const group = groups[item.index];
            if (!group) return null;
            const { id } = group.line;
            const current = id === currentId;
            // Open the part with the current match, unless the user closed it.
            const match = current ? hiddenMatch(group, query) : null;
            const traceOpen = toggled.get(`trace-${String(id)}`) ?? match === "trace";
            const detailsOpen = toggled.get(`details-${String(id)}`) ?? match === "details";
            return (
              <div
                key={item.key}
                data-index={item.index}
                ref={virtualizer.measureElement}
                className="absolute top-0 left-0 w-full"
                style={{ transform: `translateY(${String(item.start)}px)` }}
              >
                <LogRow
                  group={group}
                  query={query}
                  current={current}
                  striped={item.index % 2 === 1}
                  showDate={showDate}
                  traceOpen={traceOpen}
                  onToggleTrace={() => {
                    toggle(`trace-${String(id)}`, !traceOpen);
                  }}
                  detailsOpen={detailsOpen}
                  onToggleDetails={() => {
                    toggle(`details-${String(id)}`, !detailsOpen);
                  }}
                />
              </div>
            );
          })}
        </div>
        {/* In a search: about half of the log height, so that also the newest match can go to the middle. */}
        {currentId !== null && !follow && <div data-part="search-space" className="h-[32svh]" />}
      </div>
    </div>
  );
}
