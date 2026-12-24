// A page section that the admin can expand and collapse. The title is the section name for screen readers.
// The header shows a short summary of the values (on a phone, on its own line), and "Unsaved" when the section
// has unsaved changes.
// The body stays in the page when it is closed, so that its inputs keep their values.
import { ChevronRight } from "lucide-react";
import { useId, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export function CollapsibleSection({
  title,
  summary,
  unsaved = false,
  open,
  onToggle,
  children,
}: {
  title: string;
  summary?: string;
  unsaved?: boolean;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section aria-labelledby={`${id}-title`} className="rounded-xl border bg-card shadow-xs">
      <h2>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={`${id}-body`}
          onClick={onToggle}
          className="flex w-full flex-wrap items-center gap-x-2 gap-y-0.5 rounded-xl px-4 py-3 text-left hover:bg-muted/50 pointer-coarse:py-4"
        >
          <ChevronRight aria-hidden className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-90")} />
          <span id={`${id}-title`} className="font-medium">
            {title}
          </span>
          {unsaved && <Badge variant="warning">Unsaved</Badge>}
          {/* On a phone the summary goes on its own line under the title (after the chevron), so that it is not cut. */}
          {summary && (
            <span className="text-sm text-muted-foreground max-sm:basis-full max-sm:pl-6 sm:ml-auto sm:min-w-0 sm:truncate">
              {summary}
            </span>
          )}
        </button>
      </h2>
      <div id={`${id}-body`} hidden={!open} className="space-y-4 border-t px-4 py-4">
        {children}
      </div>
    </section>
  );
}
