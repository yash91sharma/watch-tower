// A page section with a title (h2, or h3 in a group). Screen readers get the title as the section name.
// `help` (for example an (i) button) shows next to the title. `actions` (for example buttons) show at the
// end of the title row.
import { useId, type ReactNode } from "react";

import { cn } from "@/lib/utils";

export function Section({
  title,
  level = 2,
  help,
  className,
  actions,
  children,
}: {
  title: string;
  level?: 2 | 3;
  help?: ReactNode;
  className?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const id = useId();
  const Heading = level === 2 ? "h2" : "h3";
  const heading = (
    <div className="flex items-center gap-1">
      <Heading id={id} className="font-medium">
        {title}
      </Heading>
      {help}
    </div>
  );
  return (
    <section aria-labelledby={id} className={cn("space-y-2", className)}>
      {actions ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {heading}
          {actions}
        </div>
      ) : (
        heading
      )}
      {children}
    </section>
  );
}
