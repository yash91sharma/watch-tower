// One record of the log: time, level and message in columns. On a phone, the message is below the
// time and the level. Errors are red and warnings yellow: a tint, a bar on the left and the level word.
// The lines of a stack trace are below the message, closed at first.
import { ChevronDown, ChevronRight } from "lucide-react";

import { highlight, type LogGroup, type LogLine } from "@/lib/logs";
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

/** The text with the matches of the search marked. */
export function Marked({ text, query }: { text: string; query: string }) {
  return highlight(text, query).map((part, index) =>
    part.match ? (
      <mark key={index} className="rounded-sm bg-yellow-200 text-black">
        {part.text}
      </mark>
    ) : (
      part.text
    ),
  );
}

export function LogRow({
  group: { line, more },
  query,
  current,
  striped,
  showDate,
  open,
  onToggle,
}: {
  group: LogGroup;
  query: string;
  /** This row is the current match of the search. */
  current: boolean;
  striped: boolean;
  /** The log has lines that are not from today: make room for the date. */
  showDate: boolean;
  /** The stack trace is open. */
  open: boolean;
  onToggle: () => void;
}) {
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <div
      className={cn(
        "flex flex-wrap gap-x-3 border-l-4 border-transparent px-2 py-0.5 leading-5 sm:flex-nowrap",
        striped && "bg-log-stripe",
        TINTS[line.group],
        current && "outline-2 -outline-offset-2 outline-primary",
      )}
    >
      <span className={cn("shrink-0 text-muted-foreground tabular-nums", showDate ? "sm:w-[15ch]" : "sm:w-[8ch]")}>
        {formatLogTime(line.time)}
      </span>
      <span className={cn("w-[5ch] shrink-0 text-muted-foreground uppercase", LEVEL_COLORS[line.group])}>{line.level}</span>
      <div className="min-w-0 basis-full wrap-break-word whitespace-pre-wrap sm:grow sm:basis-0">
        <div data-part="message">
          <Marked text={line.message} query={query} />
        </div>
        {more.length > 0 && (
          <button
            type="button"
            aria-expanded={open}
            className="inline-flex items-center gap-1 text-muted-foreground hover:underline pointer-coarse:min-h-11"
            onClick={onToggle}
          >
            <Chevron aria-hidden className="size-3" />
            {plural(more.length, "more line", "more lines")}
          </button>
        )}
        {open && (
          <div data-part="more">
            <Marked text={more.map((part) => part.text).join("\n")} query={query} />
          </div>
        )}
      </div>
    </div>
  );
}
