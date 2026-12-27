// One time chart of the API, drawn with uPlot (canvas): lines, or stacked areas (chart.stacked).
// The range select uses the shared range, so a change here changes all charts.
import { useEffect, useId, useRef, useState } from "react";
import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";

import type { Chart, Marker, Range } from "@/api/types";
import { ChartMarkers } from "@/components/metrics/ChartMarkers";
import { CHART_HEIGHT, chartData, chartOptions, drawMarkers, type PlacedMarker } from "@/components/metrics/chartOptions";
import { MutedText } from "@/components/ui/MutedText";
import { Select } from "@/components/ui/select";
import { useMetricsRange } from "@/lib/metricsRange";

const NO_MARKERS: Marker[] = [];

interface MetricChartProps {
  chart: Chart;
  times: number[];
  ranges: Range[];
  /** The text of the API for a range with no values. It shows on the chart. */
  emptyLabel?: string | null;
  /** The updates, crashes and alerts of the range (a dashed line each). */
  markers?: Marker[];
}

export function MetricChart({ chart, times, ranges, emptyLabel = null, markers = NO_MARKERS }: MetricChartProps) {
  const [range, setRange] = useMetricsRange(ranges);
  const box = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const [placed, setPlaced] = useState<PlacedMarker[]>([]);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const draw = markers.length > 0 ? drawMarkers(markers, setPlaced) : undefined;
    const plot = new uPlot(chartOptions(chart, element.clientWidth, draw), chartData(chart, times), element);
    const observer = new ResizeObserver(() => {
      plot.setSize({ width: element.clientWidth, height: CHART_HEIGHT });
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      plot.destroy();
    };
  }, [chart, times, markers]);

  return (
    <section aria-labelledby={titleId} className="min-w-0 rounded-xl border bg-card p-3 shadow-xs">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 id={titleId} className="text-sm font-medium">
          {chart.title}
        </h3>
        <Select
          aria-label="Range"
          size="xs"
          value={range}
          options={ranges.map((item) => ({ value: item.key, label: item.label }))}
          onChange={setRange}
        />
      </div>
      {chart.note && (
        <MutedText small className="mb-2">{chart.note}</MutedText>
      )}
      <div className="relative">
        <div ref={box} role="img" aria-label={`${chart.title} chart`} className="text-xs" />
        {markers.length > 0 && <ChartMarkers markers={placed} />}
        {emptyLabel && (
          <MutedText className="pointer-events-none absolute inset-x-6 top-12 text-center">{emptyLabel}</MutedText>
        )}
      </div>
    </section>
  );
}
