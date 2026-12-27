// The legend of the log: each level with its color and its number of records. It is also the
// level filter: a click hides or shows the level.
import { Button } from "@/components/ui/button";
import { LEVEL_GROUPS, type LevelGroup } from "@/lib/logs";
import { cn } from "@/lib/utils";

// The same tint and bar color as the rows.
const COLORS: Partial<Record<LevelGroup, string>> = {
  Error: "border-log-error-bar bg-log-error",
  Warning: "border-log-warning-bar bg-log-warning",
};

export function LogLegend({
  counts,
  hidden,
  onToggle,
}: {
  counts: Record<LevelGroup, number>;
  hidden: ReadonlySet<LevelGroup>;
  onToggle: (group: LevelGroup) => void;
}) {
  return (
    // "contents": on a phone, the last levels and the Follow button share a line.
    <div role="group" aria-label="Levels" className="contents">
      {LEVEL_GROUPS.map((group) => {
        const shown = !hidden.has(group);
        const color = COLORS[group];
        return (
          <Button
            key={group}
            size="xs"
            variant="outline"
            aria-pressed={shown}
            title={shown ? `Hide the level ${group}` : `Show the level ${group}`}
            // A hidden level has a line through it, so that the color is not the only sign.
            className={cn(!shown && "border-dashed text-muted-foreground line-through")}
            onClick={() => {
              onToggle(group);
            }}
          >
            {color && <span aria-hidden className={cn("size-3 rounded-xs border border-l-4", color)} />}
            {group} <span className="tabular-nums">{counts[group].toLocaleString("en-US")}</span>
          </Button>
        );
      })}
    </div>
  );
}
