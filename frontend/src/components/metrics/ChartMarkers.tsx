// The updates, crashes and alerts over a chart. The dashed lines are in the canvas (chartOptions.ts).
// Here each line gets a button, and its label shows on hover, focus or tap.
import { useState } from "react";

import type { PlacedMarker } from "@/components/metrics/chartOptions";
import { cn } from "@/lib/utils";

export function ChartMarkers({ markers }: { markers: PlacedMarker[] }) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const active = activeIndex === null ? undefined : markers[activeIndex];
  const hide = () => {
    setActiveIndex(null);
  };
  return (
    <>
      {markers.map((marker, index) => {
        const show = () => {
          setActiveIndex(index);
        };
        return (
          <button
            key={`${String(marker.time)}-${marker.kind}`}
            type="button"
            aria-label={marker.label}
            onPointerEnter={show}
            onPointerLeave={hide}
            onFocus={show}
            onBlur={hide}
            onClick={show}
            className="absolute w-6 -translate-x-1/2 cursor-help"
            style={{ left: marker.left, top: marker.top, height: marker.height }}
          />
        );
      })}
      {active && (
        <p
          role="tooltip"
          className={cn(
            "pointer-events-none absolute inset-x-2 top-1 z-10 rounded-md border bg-popover px-2 py-1 text-xs shadow-sm",
            active.worse && "text-destructive",
          )}
        >
          {active.label}
        </p>
      )}
    </>
  );
}
