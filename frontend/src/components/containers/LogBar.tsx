// The bar above the log: the legend, "Live" or "Paused" with the number of new records since the
// pause, and the button that starts or stops follow. It is not on the log, because there it would
// cover the newest line. A log that is not live has only the legend. After an error, the bar has
// "Stopped" and a button to try again.
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { plural } from "@/lib/utils";

interface LogBarProps {
  legend?: ReactNode;
  /** New lines can come. */
  live: boolean;
  follow: boolean;
  newRecords: number;
  onFollowChange: (follow: boolean) => void;
  /** Connect again. Only for a log that stopped after an error. */
  onRetry?: () => void;
}

export function LogBar({ legend, live, follow, newRecords, onFollowChange, onRetry }: LogBarProps) {
  return (
    <div className="flex flex-wrap items-center gap-1 border-b bg-card px-2 py-1 text-xs">
      {legend}
      {onRetry && (
        <div className="ml-auto flex items-center gap-2">
          <span className="font-medium text-destructive">Stopped</span>
          <Button size="xs" onClick={onRetry}>
            Try again
          </Button>
        </div>
      )}
      {live && !onRetry && (
        <div className="ml-auto flex items-center gap-2">
          {follow ? (
            <span className="inline-flex items-center gap-1.5 font-medium text-success">
              <span aria-hidden className="size-2 animate-pulse rounded-full bg-success motion-reduce:animate-none" />
              Live
            </span>
          ) : (
            <span className="text-muted-foreground">
              {newRecords > 0 ? `Paused · ${plural(newRecords, "new line", "new lines")}` : "Paused"}
            </span>
          )}
          <Button
            size="xs"
            variant={follow ? "outline" : "default"}
            onClick={() => {
              onFollowChange(!follow);
            }}
          >
            {follow ? "Pause" : "Follow"}
          </Button>
        </div>
      )}
    </div>
  );
}
