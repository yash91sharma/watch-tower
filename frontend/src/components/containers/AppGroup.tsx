// An app group (a Compose project) as a card: a header and a body that the admin can collapse.
// The header has the toggle (a chevron and the group name), the CPU and memory sums, the
// container count, the badges (updates, unhealthy and exited containers) and the buttons of the page.
// The page gives the body (its container table).
import { ChevronRight } from "lucide-react";
import { useEffect, useId, useRef, type ReactNode } from "react";

import type { Group } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { cn, plural } from "@/lib/utils";

// The header tint shows the update level of the group (the API decides the level).
const headerColor = { none: "bg-group-ok", update: "bg-group-update", critical: "bg-group-critical" } as const;

interface AppGroupProps {
  label: string;
  /** The number of containers in the group. */
  count: number;
  open: boolean;
  onToggle: () => void;
  /** The CPU and memory sums of the group, when there are values. */
  sums?: { cpu_label: string; mem_label: string };
  /** The update level of the group. With no level, the header has no tint. */
  update?: Group["update"];
  /** The text for the updates of the group, for example "1 critical update". */
  updateLabel?: string | null;
  /** The text for the unhealthy containers of the group, for example "1 unhealthy". */
  unhealthy?: string | null;
  /** The text for the exited containers of the group, for example "1 exited". */
  exited?: string | null;
  /** 3 when the card is in a page section with an h2. */
  headingLevel?: 2 | 3;
  /** Scroll the card into view (for example for ?group=). */
  focus?: boolean;
  /** Buttons or links of the page, at the end of the header. */
  actions?: ReactNode;
  children: ReactNode;
}

export function AppGroup({
  label,
  count,
  open,
  onToggle,
  sums,
  update,
  updateLabel,
  unhealthy,
  exited,
  headingLevel = 2,
  focus = false,
  actions,
  children,
}: AppGroupProps) {
  const id = useId();
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (focus) section.current?.scrollIntoView();
  }, [focus]);
  const Heading = headingLevel === 2 ? "h2" : "h3";
  const hasBadges = Boolean(updateLabel ?? unhealthy ?? exited);
  return (
    <section ref={section} aria-labelledby={id} className="overflow-hidden rounded-xl border bg-card shadow-xs">
      <div className={cn("flex flex-wrap items-center gap-2 px-2 py-1", update ? headerColor[update] : "bg-muted/40")}>
        <Heading id={id} className={cn("min-w-0 flex-1 font-medium break-all", hasBadges && "max-sm:basis-full")}>
          <button
            type="button"
            aria-expanded={open}
            aria-controls={`${id}-body`}
            onClick={onToggle}
            className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left hover:bg-muted active:bg-muted pointer-coarse:py-3"
          >
            <ChevronRight aria-hidden className={cn("size-4 text-muted-foreground transition-transform", open && "rotate-90")} />
            {label}
          </button>
        </Heading>
        {hasBadges && (
          // On a phone, the badges are on their own line, below the name. The border keeps a badge clear on a tint of its color.
          <div className="flex flex-wrap gap-2 *:border-current/30 max-sm:flex-1 max-sm:pb-1 max-sm:pl-8">
            {updateLabel && <Badge variant={update === "critical" ? "destructive" : "info"}>{updateLabel}</Badge>}
            {unhealthy && <Badge variant="destructive">{unhealthy}</Badge>}
            {/* Not red: a container can exit because its job is done. */}
            {exited && <Badge variant="outline">{exited}</Badge>}
          </div>
        )}
        {sums && (
          // A fixed width: the sums of all groups are in one column, and the layout does not move when a value changes.
          <span className="hidden w-72 justify-end gap-3 pr-2 text-sm text-muted-foreground sm:flex">
            <span>CPU {sums.cpu_label}</span>
            <span>Memory {sums.mem_label}</span>
          </span>
        )}
        <span className="pr-2 text-sm text-muted-foreground">{plural(count, "container", "containers")}</span>
        {actions}
      </div>
      <div id={`${id}-body`} hidden={!open} className="border-t px-2 pb-1">
        {children}
      </div>
    </section>
  );
}
