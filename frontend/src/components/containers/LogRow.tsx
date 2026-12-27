// One record of the log: time, level and message in columns. On a phone, the message is below the
// time and the level. Errors are red and warnings yellow: a tint, a bar on the left and the level word.
// The lines of a stack trace are below the message, closed at first. A click on the row shows its details.
import { ChevronDown, ChevronRight } from "lucide-react";
import type { MouseEvent } from "react";

import { LogDetails } from "@/components/containers/LogDetails";
import { Marked } from "@/components/containers/Marked";
import type { LogGroup, LogLine } from "@/lib/logs";
import { formatLogTime } from "@/lib/time";
import { cn, plural } from "@/lib/utils";

const TINTS: Partial<Record<LogLine["group"], string>> = {
  Error: "border-log-error-bar bg-log-error",
  Warning: "border-log-warning-bar bg-log-warning",
};
const LEVEL_COLORS: Partial<Record<LogLine["group"], string>> = {
  Error: "font-semibold text-destructive",
  Warning: "font-semibold text-warning",
};

function Chevron({ open }: { open: boolean }) {
  const Icon = open ? ChevronDown : ChevronRight;
  return <Icon aria-hidden className="size-3" />;
}

export function LogRow({
  group,
  query,
  current,
  striped,
  showDate,
  traceOpen,
  onToggleTrace,
  detailsOpen,
  onToggleDetails,
}: {
  group: LogGroup;
  query: string;
  /** This row is the current match of the search. */
  current: boolean;
  striped: boolean;
  /** The log has lines that are not from today: make room for the date. */
  showDate: boolean;
  traceOpen: boolean;
  onToggleTrace: () => void;
  detailsOpen: boolean;
  onToggleDetails: () => void;
}) {
  const { line, more } = group;

  function onRowClick(event: MouseEvent<HTMLDivElement>) {
    // Not for a button or the open details, and not when the user selects text to copy it.
    const inside = event.target instanceof Element && event.target.closest('button, [data-part="details"]');
    if (inside || window.getSelection()?.isCollapsed === false) return;
    onToggleDetails();
  }

  return (
    <div
      className={cn(
        "flex flex-wrap gap-x-3 border-l-4 border-transparent px-2 py-0.5 leading-5 sm:flex-nowrap",
        striped && "bg-log-stripe",
        TINTS[line.group],
        current && "outline-2 -outline-offset-2 outline-primary",
      )}
      onClick={onRowClick}
    >
      {/* For the keyboard and screen readers. On a touch screen, the full row is the target. */}
      <button type="button" aria-label="Details" aria-expanded={detailsOpen} className="-mr-2 h-5 shrink-0" onClick={onToggleDetails}>
        <Chevron open={detailsOpen} />
      </button>
      <span className={cn("shrink-0 text-muted-foreground tabular-nums", showDate ? "sm:w-[15ch]" : "sm:w-[8ch]")}>
        {formatLogTime(line.time)}
      </span>
      <span className={cn("w-[5ch] shrink-0 text-muted-foreground uppercase", LEVEL_COLORS[line.group])}>{line.level}</span>
      <div className="min-w-0 basis-full wrap-break-word whitespace-pre-wrap sm:grow sm:basis-0">
        <div>
          <span data-part="message">
            <Marked text={line.message} query={query} />
          </span>
          {line.summary && (
            <span data-part="summary" className="ml-3 text-muted-foreground">
              <Marked text={line.summary} query={query} />
            </span>
          )}
        </div>
        {more.length > 0 && (
          <button
            type="button"
            aria-expanded={traceOpen}
            className="inline-flex items-center gap-1 text-muted-foreground hover:underline pointer-coarse:min-h-11"
            onClick={onToggleTrace}
          >
            <Chevron open={traceOpen} />
            {plural(more.length, "more line", "more lines")}
          </button>
        )}
        {traceOpen && (
          <div data-part="more">
            <Marked text={more.map((part) => part.text).join("\n")} query={query} />
          </div>
        )}
        {detailsOpen && <LogDetails group={group} query={query} />}
      </div>
    </div>
  );
}
