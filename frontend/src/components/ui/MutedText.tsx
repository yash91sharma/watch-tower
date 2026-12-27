import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** A paragraph of secondary text: a hint, an empty state, or (with role="status") the result of an action. */
export function MutedText({ small = false, className, ...props }: ComponentProps<"p"> & { small?: boolean }) {
  return <p className={cn(small ? "text-xs" : "text-sm", "text-muted-foreground", className)} {...props} />;
}
