// A page section that the admin can expand and collapse. The title is the section name for screen readers.
// The header shows a short summary of the values (on a phone, on its own line), and "Unsaved" when the section
// has unsaved changes. The title is an h2, or an h3 in a group. `id` is the target of a link to the section.
// The body stays in the page when it is closed, so that its inputs keep their values.
import { ChevronRight } from "lucide-react";
import { useId, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export function CollapsibleSection({
  id: sectionId,
  title,
  level = 2,
  summary,
  unsaved = false,
  open,
  onToggle,
  children,
}: {
  id?: string;
  title: string;
  level?: 2 | 3;
  summary?: string;
  unsaved?: boolean;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const id = useId();
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <section id={sectionId} aria-labelledby={`${id}-title`} className="rounded-xl border bg-card shadow-xs">
      <Heading>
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
      </Heading>
      <div id={`${id}-body`} hidden={!open} className="space-y-4 border-t px-4 py-4">
        {children}
      </div>
    </section>
  );
}
