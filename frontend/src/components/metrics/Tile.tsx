import type { ComponentProps } from "react";

interface TileProps extends ComponentProps<"div"> {
  title: string;
  value: string;
}

/** A small card with one value. `children` show under the value. */
export function Tile({ title, value, children, ...props }: TileProps) {
  return (
    <div className="space-y-1 rounded-xl border bg-card p-3 shadow-xs" {...props}>
      <p className="text-xs text-muted-foreground">{title}</p>
      <p className="text-sm font-medium">{value}</p>
      {children}
    </div>
  );
}
