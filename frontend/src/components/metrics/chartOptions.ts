// The uPlot options, data and markers of a chart from the API. No React here.
import type uPlot from "uplot";

import type { Chart, Marker } from "@/api/types";
import { axisSize, BYTE_STEPS, formatTick, formatTicks, seriesColorVar } from "@/lib/ticks";

export const CHART_HEIGHT = 160;

/** The color of the area of a stacked series: its color at 60%. */
function fillAlpha(hex: string): string {
  return hex.startsWith("#") && hex.length === 7 ? `${hex}99` : hex;
}

/** Each series on top of the series before it. A gap keeps the height of the series below. */
function stackSeries(chart: Chart, slotCount: number): (number | null)[][] {
  const tops = Array<number | null>(slotCount).fill(null);
  return chart.series.map((series) =>
    series.values.map((value, slot) => {
      if (value !== null) tops[slot] = (tops[slot] ?? 0) + value;
      return tops[slot] ?? null;
    }),
  );
}

/** The uPlot data of a chart: the times, then the values of each series. */
export function chartData(chart: Chart, times: number[]): uPlot.AlignedData {
  return [times, ...(chart.stacked ? stackSeries(chart, times.length) : chart.series.map((series) => series.values))];
}

/** A marker with its place over the chart box (CSS px). */
export interface PlacedMarker extends Marker {
  left: number;
  top: number;
  height: number;
}

/**
 * The uPlot draw hook of the markers: a dashed line at each marker time (red when the
 * update made the app worse), and the places for the buttons over the chart.
 */
export function drawMarkers(markers: Marker[], onPlace: (placed: PlacedMarker[]) => void) {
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

/** The uPlot options of a chart. */
export function chartOptions(chart: Chart, width: number, draw?: (plot: uPlot) => void): uPlot.Options {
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
    height: CHART_HEIGHT,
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
          // Stacked: only areas. The line of a series with only zeros is on the top of the series
          // below it, so an app with no errors would look like it has only errors.
          width: stacked ? 0 : 2,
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
