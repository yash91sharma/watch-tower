import { QueryClient, QueryClientProvider, queryOptions } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type uPlot from "uplot";
import { expect, test } from "vitest";

import type { HistoryView, RangeKey } from "@/api/types";
import { HistoryCharts } from "@/components/metrics/HistoryCharts";
import { MetricChart } from "@/components/metrics/MetricChart";
import { history, overview } from "@/test/fixtures";
import { gate } from "@/test/gate";
import { plots, resizeCallbacks } from "@/test/uplot";

const ranges = overview().ranges;
const [cpu] = history().charts;
// The axis and legend callbacks do not read the plot.
const noPlot = {} as unknown as uPlot;

test("the chart has its title, the series labels and the data of the API", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  expect(screen.getByRole("heading", { name: "CPU" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "CPU chart" })).toBeInTheDocument();
  const [plot] = plots;
  expect(plot?.data).toEqual([
    [1, 2],
    [1, null],
  ]);
  expect(plot?.options.series.map((series) => series.label)).toEqual([undefined, "CPU"]);
});

test("the y axis stops at the max of the chart and starts at 0", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  const range = plots[0]?.options.scales?.y?.range as (u: uPlot, min: number, max: number) => [number, number];
  expect(range(noPlot, 2, 300)).toEqual([0, 100]);
  expect(range(noPlot, 0, 4)).toEqual([0, 4.4]);
  expect(range(noPlot, 0, 0)).toEqual([0, 1]);
});

test("a range change in one chart changes the select of all charts", async () => {
  if (!cpu) throw new Error("no chart");
  render(
    <>
      <MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />
      <MetricChart chart={{ ...cpu, key: "memory", title: "Memory", max: null }} times={[1, 2]} ranges={ranges} />
    </>,
  );
  const [first, second] = screen.getAllByRole("combobox", { name: "Range" });
  if (!first || !second) throw new Error("no select");

  await userEvent.selectOptions(first, "7 days");

  expect(first).toHaveValue("7d");
  expect(second).toHaveValue("7d");
});

test("the legend values use the unit of the chart", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  const value = plots[0]?.options.series[1]?.value as (u: uPlot, v: number | null) => string;
  expect(value(noPlot, 25)).toBe("25%");
  expect(value(noPlot, null)).toBe("-");
  const ticks = plots[0]?.options.axes?.[1]?.values as (u: uPlot, t: number[]) => string[];
  expect(ticks(noPlot, [0, 50])).toEqual(["0%", "50%"]);
  // A small CPU value: the ticks keep the digits that make them different.
  expect(ticks(noPlot, [0, 0.002, 0.004])).toEqual(["0.000%", "0.002%", "0.004%"]);
  const size = plots[0]?.options.axes?.[1]?.size as (u: uPlot, labels: string[]) => number;
  expect(size(noPlot, ["0.000%", "0.002%"])).toBe(58);
});

test("a byte chart has binary tick steps, so that the ticks are round in KiB, MiB and GiB", () => {
  if (!cpu) throw new Error("no chart");
  render(
    <>
      <MetricChart chart={{ ...cpu, key: "memory", title: "Memory", unit: "bytes", max: null }} times={[1, 2]} ranges={ranges} />
      <MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />
    </>,
  );

  const incrs = plots[0]?.options.axes?.[1]?.incrs as number[];
  // Not 2,000,000 B (1.907 MiB) and not 0.5 B.
  expect(incrs).toContain(512 * 1024);
  expect(incrs).toContain(2 ** 30);
  expect(incrs.every((step) => Number.isInteger(Math.log2(step)) && step >= 1)).toBe(true);
  // A percent chart keeps the uPlot steps (10, 20, 25, 50).
  expect(plots[1]?.options.axes?.[1]?.incrs).toBeUndefined();
});

test("a range with no values shows the text of the API on the chart", () => {
  if (!cpu) throw new Error("no chart");
  const { rerender } = render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} emptyLabel={null} />);
  expect(screen.queryByText("No values in this range.")).not.toBeInTheDocument();

  rerender(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} emptyLabel="No values in this range." />);

  expect(screen.getByText("No values in this range.")).toBeInTheDocument();
});

test("a new chart replaces the old one", () => {
  if (!cpu) throw new Error("no chart");
  const { rerender, unmount } = render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  rerender(<MetricChart chart={cpu} times={[2, 3]} ranges={ranges} />);
  unmount();

  expect(plots.map((plot) => plot.destroyed)).toEqual([true, true]);
});

test("a resize of the box sets the chart size", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  resizeCallbacks[0]?.();

  expect(plots[0]?.sizes).toEqual([{ width: 0, height: 160 }]);
});

test("a chart with no max scales the y axis to its values", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={{ ...cpu, max: null }} times={[1, 2]} ranges={ranges} />);

  const range = plots[0]?.options.scales?.y?.range as (u: uPlot, min: number, max: number) => [number, number];
  expect(range(noPlot, 0, 1000)).toEqual([0, 1100]);
});

test("the history charts get the history of the shared range and show each chart, with the times and the empty label", async () => {
  if (!cpu) throw new Error("no chart");
  const memory = { ...cpu, key: "memory", title: "Memory", unit: "bytes" as const, max: null };
  localStorage.setItem("wt.metricsRange", "7d");
  const asked: RangeKey[] = [];
  const query = (range: RangeKey) =>
    queryOptions({
      queryKey: ["history", range],
      queryFn: () => {
        asked.push(range);
        return history({ charts: [cpu, memory], empty_label: "No values." });
      },
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <HistoryCharts ranges={ranges} query={query} />
    </QueryClientProvider>,
  );

  expect(screen.getByText("Loading charts…")).toBeInTheDocument();
  expect((await screen.findAllByRole("heading")).map((item) => item.textContent)).toEqual(["CPU", "Memory"]);
  expect(asked).toEqual(["7d"]);
  expect(screen.getAllByText("No values.")).toHaveLength(2);
  expect(plots.map((plot) => plot.data[0])).toEqual([history().times, history().times]);
});

test("stacked chart computes cumulative bands, raw hover values, and renders note", () => {
  if (!cpu) throw new Error("no chart");
  document.documentElement.style.setProperty("--series-1", "#2a78d6");
  document.documentElement.style.setProperty("--series-6", "#64748b");
  document.documentElement.style.setProperty("--series-7", "#94a3b8");
  const stacked = {
    ...cpu,
    stacked: true,
    note: "Load is VM-wide.",
    series: [
      { key: "app:web", label: "web", values: [10, null] },
      { key: "other", label: "Other apps", values: [5, 8] },
      { key: "overhead", label: "VM overhead", values: [2, null] },
    ],
  };

  render(<MetricChart chart={stacked} times={[1, 2]} ranges={ranges} />);

  expect(screen.getByText("Load is VM-wide.")).toBeInTheDocument();
  const plot = plots[0];
  expect(plot?.data).toEqual([
    [1, 2],
    [10, null],
    [15, 8],
    [17, 8],
  ]);
  expect(plot?.options.bands).toHaveLength(2);
  const s1Val = plot?.options.series[1]?.value as (
    u: uPlot,
    v: number | null,
    sIdx: number,
    dIdx: number | null,
  ) => string;
  expect(s1Val(noPlot, 10, 1, 0)).toBe("10%");
  expect(s1Val(noPlot, null, 1, 1)).toBe("-");
  expect(s1Val(noPlot, null, 1, null)).toBe("-");
});

test("a stacked chart has only areas: the line of a series with only zeros would cover the series below it", () => {
  if (!cpu) throw new Error("no chart");
  document.documentElement.style.setProperty("--series-1", "#2a78d6");
  document.documentElement.style.setProperty("--series-2", "#eb6834");
  const series = [
    { key: "2xx", label: "2xx", values: [10, 12] },
    { key: "5xx", label: "5xx", values: [0, 0] },
  ];

  render(<MetricChart chart={{ ...cpu, series, stacked: true }} times={[1, 2]} ranges={ranges} />);
  render(<MetricChart chart={{ ...cpu, series, stacked: false }} times={[1, 2]} ranges={ranges} />);

  const widths = plots.map((plot) => plot.options.series.slice(1).map((item) => item.width));
  expect(widths).toEqual([
    [0, 0],
    [2, 2],
  ]);
  // With no line, the area has a strong color (60%).
  expect(plots[0]?.options.series[1]?.fill).toBe("#2a78d699");
  expect(plots[0]?.options.bands?.[0]?.fill).toBe("#eb683499");
});

test("history charts view toggle switches between Total and By app", async () => {
  if (!cpu) throw new Error("no chart");
  const user = userEvent.setup();
  const changes: string[] = [];
  const query = (range: RangeKey) =>
    queryOptions({
      queryKey: ["history-toggle", range],
      queryFn: () => history({ charts: [cpu] }),
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <HistoryCharts
        ranges={ranges}
        query={query}
        view="total"
        onViewChange={(next) => {
          changes.push(next);
        }}
      />
    </QueryClientProvider>,
  );

  await screen.findByRole("heading", { name: "CPU" });
  await user.click(screen.getByRole("button", { name: "By app" }));
  expect(changes).toEqual(["by_app"]);
});

/** The aria-busy value of the chart grid that has the CPU chart. */
function chartsBusy() {
  return screen.getByRole("heading", { name: "CPU" }).closest("[aria-busy]")?.getAttribute("aria-busy");
}

test("a range change keeps the old charts on the screen, shown as busy, until the new history comes", async () => {
  if (!cpu) throw new Error("no chart");
  const user = userEvent.setup();
  const slow = gate();
  const query = (range: RangeKey) =>
    queryOptions({
      queryKey: ["history-range-busy", range],
      queryFn: async () => {
        if (range === "24h") await slow.promise;
        return history({ range, charts: [cpu] });
      },
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <HistoryCharts ranges={ranges} query={query} />
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { name: "CPU" });
  expect(chartsBusy()).toBe("false");

  await user.selectOptions(screen.getByRole("combobox", { name: "Range" }), "24 hours");

  expect(screen.queryByText("Loading charts…")).not.toBeInTheDocument();
  expect(chartsBusy()).toBe("true");
  slow.release();
  await waitFor(() => {
    expect(chartsBusy()).toBe("false");
  });
});

test("a view change keeps the old charts on the screen, shown as busy, until the new history comes", async () => {
  if (!cpu) throw new Error("no chart");
  const slow = gate();
  const query = (view: HistoryView) => (range: RangeKey) =>
    queryOptions({
      queryKey: ["history-view-busy", range, view],
      queryFn: async () => {
        if (view === "by_app") await slow.promise;
        return history({ range, charts: [cpu] });
      },
    });
  const client = new QueryClient();
  const { rerender } = render(
    <QueryClientProvider client={client}>
      <HistoryCharts ranges={ranges} query={query("total")} view="total" onViewChange={() => undefined} />
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { name: "CPU" });

  rerender(
    <QueryClientProvider client={client}>
      <HistoryCharts ranges={ranges} query={query("by_app")} view="by_app" onViewChange={() => undefined} />
    </QueryClientProvider>,
  );

  expect(screen.queryByText("Loading charts…")).not.toBeInTheDocument();
  expect(chartsBusy()).toBe("true");
  slow.release();
  await waitFor(() => {
    expect(chartsBusy()).toBe("false");
  });
});

test("on a touch screen, the range select is large enough to tap", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  expect(screen.getByRole("combobox", { name: "Range" })).toHaveClass("pointer-coarse:h-10");
});

/** A fake plot for the draw hook: the plot area starts at 40 px, 1 px for each second. */
function drawPlot() {
  const lines: number[] = [];
  const ctx = {
    save: () => undefined,
    restore: () => undefined,
    setLineDash: () => undefined,
    beginPath: () => undefined,
    moveTo: (x: number) => lines.push(x),
    lineTo: () => undefined,
    stroke: () => undefined,
  };
  const plot = {
    ctx,
    bbox: { left: 40, top: 0, width: 100, height: 120 },
    valToPos: (value: number) => value - 1000,
  } as unknown as uPlot;
  return { plot, lines };
}

test("the markers draw a dashed line and show their label on hover or tap", async () => {
  if (!cpu) throw new Error("no chart");
  const user = userEvent.setup();
  const markers = [
    { time: 1030, kind: "update" as const, label: "Updated 1.8 → 1.9. Errors 0.2% → 4.1%", worse: true },
    { time: 1060, kind: "crash" as const, label: "Crashed", worse: false },
  ];
  render(<MetricChart chart={cpu} times={[1000, 1100]} ranges={ranges} markers={markers} />);
  const draw = plots[0]?.options.hooks?.draw?.[0];
  const { plot, lines } = drawPlot();

  act(() => {
    draw?.(plot);
  });

  expect(lines).toEqual([30, 60]);
  const update = screen.getByRole("button", { name: "Updated 1.8 → 1.9. Errors 0.2% → 4.1%" });
  expect(update).toHaveStyle({ left: "70px" });
  expect(screen.getByRole("button", { name: "Crashed" })).toHaveStyle({ left: "100px" });
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();

  await user.hover(update);
  expect(screen.getByRole("tooltip")).toHaveTextContent("Updated 1.8 → 1.9. Errors 0.2% → 4.1%");
  await user.unhover(update);
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Crashed" }));
  expect(screen.getByRole("tooltip")).toHaveTextContent("Crashed");
});

test("a chart with no markers has no draw hook", () => {
  if (!cpu) throw new Error("no chart");
  render(<MetricChart chart={cpu} times={[1, 2]} ranges={ranges} />);

  expect(plots[0]?.options.hooks?.draw).toBeUndefined();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});
