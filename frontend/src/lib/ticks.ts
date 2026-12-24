// The text of the chart axis ticks and legend values, from the unit that the API sends.
// This is display format only: the backend gives the labels of all current values.
import type { Chart } from "@/api/types";

type Unit = Chart["unit"];

const BYTE_UNITS = ["B", "KiB", "MiB", "GiB", "TiB"];

/**
 * The tick steps of a byte axis: 1 B, 2 B, 4 B ... 512 TiB. A power of 2 is a round
 * value in KiB, MiB and GiB (512 KiB = 0.5 MiB). The uPlot steps are decimal (2,000,000 B
 * shows as 1.907 MiB) and can be less than 1 B.
 */
export const BYTE_STEPS = Array.from({ length: 50 }, (_, index) => 2 ** index);

/** A value with 3 significant digits below 10 (0.0412, 2.5), else 1 or 0 decimals (25, 123). */
function short(value: number): string {
  const size = Math.abs(value);
  if (size >= 100) return value.toFixed(0);
  if (size >= 10) return String(Number(value.toFixed(1)));
  return String(Number(value.toPrecision(3)));
}

/** The binary unit (KiB = 1024 B) of a byte value, and the divisor for that unit. */
function byteUnit(value: number): { name: string; divisor: number } {
  let index = 0;
  while (Math.abs(value) >= 1024 ** (index + 1) && index < BYTE_UNITS.length - 1) index += 1;
  return { name: BYTE_UNITS[index] ?? "B", divisor: 1024 ** index };
}

/** The unit name and divisor of a value: the binary unit of bytes, seconds from 1000 ms. */
function scaleOf(value: number, unit: Unit): { name: string; divisor: number } {
  if (unit === "bytes" || unit === "bytes_per_second") return byteUnit(value);
  if (unit === "ms") return Math.abs(value) >= 1000 ? { name: "s", divisor: 1000 } : { name: "ms", divisor: 1 };
  return { name: "", divisor: 1 };
}

/**
 * The text of one number in its unit, with `text` for the number part. `scaleValue` picks
 * the unit (KiB, s): the largest tick, so that all ticks have the same unit.
 */
function withUnit(value: number, unit: Unit, text: (scaled: number) => string, scaleValue = value): string {
  if (unit === "percent") return `${text(value)}%`;
  if (unit === "load") return text(value);
  if (unit === "per_minute") return `${text(value)}/min`;
  const { name, divisor } = scaleOf(scaleValue, unit);
  return `${text(value / divisor)} ${name}${unit === "bytes_per_second" ? "/s" : ""}`;
}

/** One value, for example in the legend on hover. A small value keeps its digits (0.0412%). */
export function formatTick(value: number, unit: Unit): string {
  return withUnit(value, unit, short);
}

/**
 * The labels of the y-axis ticks. All ticks have the same unit and the same decimals: just
 * enough to tell two ticks apart (0.000%, 0.002%, 0.004% for a small CPU value).
 */
export function formatTicks(ticks: number[], unit: Unit): string[] {
  const largest = Math.max(0, ...ticks.map(Math.abs));
  const { divisor } = scaleOf(largest, unit);
  const steps = ticks.slice(1).map((tick, index) => tick - (ticks[index] ?? 0));
  const step = Math.min(...steps.filter((value) => value > 0)) / divisor;
  if (!Number.isFinite(step)) return ticks.map((tick) => formatTick(tick, unit));
  const scaled = ticks.map((tick) => tick / divisor);
  // The fewest decimals that show each tick exactly (0.025 needs 3). A small tolerance:
  // a tick of 0.1 can be 0.09999999 after the divide.
  let decimals = 0;
  while (decimals < 6 && scaled.some((tick) => Math.abs(Number(tick.toFixed(decimals)) - tick) > step / 1000)) {
    decimals += 1;
  }
  return ticks.map((tick) => withUnit(tick, unit, (value) => value.toFixed(decimals), largest));
}

/** The width (px) of the y axis: enough for the longest tick label. */
export function axisSize(labels: string[] | undefined): number {
  const longest = Math.max(0, ...(labels ?? []).map((label) => label.length));
  return Math.max(48, longest * 7 + 16);
}

const SERIES_SLOTS = 5;

/** The CSS color variable name for a chart series or breakdown slice. */
export function seriesColorVar(keyOrKind: string, index: number): string {
  if (keyOrKind === "other") return "--series-6";
  if (keyOrKind === "overhead") return "--series-7";
  return `--series-${String((index % SERIES_SLOTS) + 1)}`;
}
