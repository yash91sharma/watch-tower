// A time chart of the API (one chart of a history response), drawn with uPlot (canvas).
// The range select uses the shared range, so a change here changes all charts.
// Supports normal multi-line charts and stacked area charts (chart.stacked === true).
// HistoryCharts gets a history response for the shared range and shows all its charts.
import { keepPreviousData, type QueryKey, useQuery, type UseQueryOptions } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";

import type { Chart, History, HistoryView, Marker, Range, RangeKey } from "@/api/types";
import { QueryPending } from "@/components/ui/QueryPending";
import { useMetricsRange } from "@/lib/metricsRange";
import { axisSize, BYTE_STEPS, formatTick, formatTicks, seriesColorVar } from "@/lib/ticks";
import { busyFade, cn } from "@/lib/utils";

const HEIGHT = 160;
const NO_MARKERS: Marker[] = [];

function fillAlpha(hex: string): string {
  return hex.startsWith("#") && hex.length === 7 ? `${hex}4d` : hex;
}

function stackSeries(chart: Chart, slotCount: number): (number | null)[][] {
  const running: (number | null)[] = Array<null>(slotCount).fill(null);
  return chart.series.map((series) =>
    series.values.map((val, i) => {
      if (val !== null) {
        running[i] = (running[i] ?? 0) + val;
      }
      return running[i] ?? null;
    }),
  );
}

/** A marker with its place over the chart box (CSS px). */
interface PlacedMarker extends Marker {
  left: number;
  top: number;
  height: number;
}

/**
 * The uPlot draw hook of the markers: a dashed line at each marker time (red when the
 * update made the app worse), and the places for the buttons over the chart.
 */
function drawMarkers(markers: Marker[], onPlace: (placed: PlacedMarker[]) => void) {
  return (plot: uPlot) => {
    const styles = getComputedStyle(document.documentElement);
    const ratio = window.devicePixelRatio || 1;
    const { ctx, bbox } = plot;
    ctx.save();
    ctx.setLineDash([4 * ratio, 4 * ratio]);
    ctx.lineWidth = ratio;
    for (const marker of markers) {
      ctx.strokeStyle = styles.getPropertyValue(marker.worse ? "--destructive" : "--muted-foreground").trim();
      const x = plot.valToPos(marker.time, "x", true);
      ctx.beginPath();
      ctx.moveTo(x, bbox.top);
      ctx.lineTo(x, bbox.top + bbox.height);
      ctx.stroke();
    }
    ctx.restore();
    onPlace(
      markers.map((marker) => ({
        ...marker,
        left: bbox.left / ratio + plot.valToPos(marker.time, "x"),
        top: bbox.top / ratio,
        height: bbox.height / ratio,
      })),
    );
  };
}

function options(chart: Chart, width: number, draw?: (plot: uPlot) => void): uPlot.Options {
  const styles = getComputedStyle(document.documentElement);
  const cssColor = (name: string) => styles.getPropertyValue(name).trim();
  const axis = { stroke: cssColor("--muted-foreground"), grid: { stroke: cssColor("--border"), width: 1 }, ticks: { show: false } };
  const stacked = chart.stacked;
  const strokes = chart.series.map((series, index) => cssColor(seriesColorVar(series.key, index)));
  const bands: uPlot.Band[] = stacked
    ? chart.series.slice(1).map((_, idx) => ({
        series: [idx + 2, idx + 1],
        fill: fillAlpha(strokes[idx + 1] ?? ""),
      }))
    : [];

  return {
    width,
    height: HEIGHT,
    bands,
    ...(draw ? { hooks: { draw: [draw] } } : {}),
    series: [
      {},
      ...chart.series.map((series, index) => {
        const stroke = strokes[index] ?? "";
        return {
          label: series.label,
          stroke,
          fill: stacked && index === 0 ? fillAlpha(stroke) : undefined,
          width: stacked ? 1.5 : 2,
          points: { show: false },
          value: (_: uPlot, value: number | null, _seriesIdx: number, dataIdx: number | null) => {
            const shown = stacked ? (dataIdx === null ? null : (series.values[dataIdx] ?? null)) : value;
            return shown === null ? "-" : formatTick(shown, chart.unit);
          },
        };
      }),
    ],
    axes: [
      axis,
      {
        ...axis,
        // The tick labels have enough decimals to tell them apart, and the axis fits them.
        size: (_: uPlot, labels: string[] | undefined) => axisSize(labels),
        values: (_: uPlot, ticks: number[]) => formatTicks(ticks, chart.unit),
        ...(chart.unit === "bytes" || chart.unit === "bytes_per_second" ? { incrs: BYTE_STEPS } : {}),
      },
    ],
    scales: {
      // From 0. The top is a bit above the largest value, but not above the max of the chart.
      y: {
        range: (_: uPlot, _min: number, max: number): uPlot.Range.MinMax => [
          0,
          Math.min(chart.max ?? Infinity, max > 0 ? Number((max * 1.1).toPrecision(6)) : 1),
        ],
      },
    },
  };
}

export function MetricChart({
  chart,
  times,
  ranges,
  emptyLabel = null,
  markers = NO_MARKERS,
}: {
  chart: Chart;
  times: number[];
  ranges: Range[];
  /** The text of the API for a range with no values. It shows on the chart. */
  emptyLabel?: string | null;
  /** The updates, crashes and alerts of the range (a dashed line each). */
  markers?: Marker[];
}) {
  const [range, setRange] = useMetricsRange(ranges);
  const box = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const [placed, setPlaced] = useState<PlacedMarker[]>([]);
  // The marker that shows its label (hover, focus or tap).
  const [active, setActive] = useState<number | null>(null);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const seriesData = chart.stacked ? stackSeries(chart, times.length) : chart.series.map((series) => series.values);
    const data: uPlot.AlignedData = [times, ...seriesData];
    const draw = markers.length > 0 ? drawMarkers(markers, setPlaced) : undefined;
    const plot = new uPlot(options(chart, element.clientWidth, draw), data, element);
    const observer = new ResizeObserver(() => {
      plot.setSize({ width: element.clientWidth, height: HEIGHT });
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
        <select
          aria-label="Range"
          value={range}
          onChange={(event) => {
            setRange(event.target.value as RangeKey);
          }}
          className="rounded-md border bg-background px-1 py-0.5 text-xs pointer-coarse:h-10 pointer-coarse:px-2 pointer-coarse:text-sm"
        >
          {ranges.map((item) => (
            <option key={item.key} value={item.key}>
              {item.label}
            </option>
          ))}
        </select>
      </div>
      {chart.note && <p className="mb-2 text-xs text-muted-foreground">{chart.note}</p>}
      <div className="relative">
        <div ref={box} role="img" aria-label={`${chart.title} chart`} className="text-xs" />
        {(markers.length > 0 ? placed : []).map((marker, index) => (
          <button
            key={`${String(marker.time)}-${marker.kind}`}
            type="button"
            aria-label={marker.label}
            onPointerEnter={() => {
              setActive(index);
            }}
            onPointerLeave={() => {
              setActive(null);
            }}
            onFocus={() => {
              setActive(index);
            }}
            onBlur={() => {
              setActive(null);
            }}
            onClick={() => {
              setActive(index);
            }}
            className="absolute w-6 -translate-x-1/2 cursor-help"
            style={{ left: marker.left, top: marker.top, height: marker.height }}
          />
        ))}
        {active !== null && placed[active] && (
          <p
            role="tooltip"
            className={cn(
              "pointer-events-none absolute inset-x-2 top-1 z-10 rounded-md border bg-popover px-2 py-1 text-xs shadow-sm",
              placed[active].worse && "text-destructive",
            )}
          >
            {placed[active].label}
          </p>
        )}
        {emptyLabel && (
          <p className="pointer-events-none absolute inset-x-6 top-12 text-center text-sm text-muted-foreground">
            {emptyLabel}
          </p>
        )}
      </div>
    </section>
  );
}

/**
 * The charts of the history of the shared range, two per row on a large screen.
 * Optional `view` and `onViewChange` show a "Total" / "By app" toggle above the charts.
 * A range or view change keeps the old charts (faded) until the new history comes, so the
 * page does not get shorter and the scroll position stays.
 */
export function HistoryCharts<Data, Key extends QueryKey>({
  ranges,
  query,
  view,
  onViewChange,
}: {
  ranges: Range[];
  /** The query of the history. A `select` can take the history from a larger answer. */
  query: (range: RangeKey) => UseQueryOptions<Data, Error, History, Key>;
  view?: HistoryView;
  onViewChange?: (view: HistoryView) => void;
}) {
  const [range] = useMetricsRange(ranges);
  const { data, error, isPlaceholderData } = useQuery({ ...query(range), placeholderData: keepPreviousData });
  if (data === undefined) return <QueryPending error={error} text="Loading charts…" />;
  return (
    <div className="space-y-3">
      {view !== undefined && onViewChange !== undefined && (
        <div className="flex items-center justify-end gap-1" role="group" aria-label="Chart view">
          {(
            [
              { key: "total", label: "Total" },
              { key: "by_app", label: "By app" },
            ] as const
          ).map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={view === item.key}
              onClick={() => {
                onViewChange(item.key);
              }}
              className="rounded-md border px-2.5 py-1 text-xs font-medium aria-pressed:border-primary aria-pressed:bg-accent aria-pressed:text-foreground"
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
      <div aria-busy={isPlaceholderData} className={cn("grid gap-3 lg:grid-cols-2", busyFade(isPlaceholderData))}>
        {data.charts.map((chart) => (
          <MetricChart
            key={`${chart.key}-${view ?? "total"}`}
            chart={chart}
            times={data.times}
            ranges={ranges}
            emptyLabel={data.empty_label}
            markers={data.markers}
          />
        ))}
      </div>
    </div>
  );
}
