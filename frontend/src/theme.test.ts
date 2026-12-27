// The contrast of the theme colors in index.css (light and dark), for easy reading on a phone.
// Text: 7:1 or more on each surface (WCAG AAA). Input borders: 3:1 or more (WCAG 1.4.11).
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, test } from "vitest";

// Vitest runs in frontend/.
const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");

/** The `--name: #hex;` colors of a CSS block. */
function colors(block: string): Record<string, string> {
  const pairs = [...block.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6});/gi)].map((m): [string, string] => [m[1] ?? "", m[2] ?? ""]);
  return Object.fromEntries(pairs);
}

const DARK = "@media (prefers-color-scheme: dark) {";
const light = colors(css.slice(css.indexOf(":root {"), css.indexOf(DARK)));
const dark = colors(css.slice(css.indexOf(DARK)));

/** The WCAG contrast ratio of two #rrggbb colors. */
function contrast(a: string, b: string): number {
  const luminance = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((i) => {
      const v = parseInt(hex.slice(i, i + 2), 16) / 255;
      return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * (r ?? 0) + 0.7152 * (g ?? 0) + 0.0722 * (bl ?? 0);
  };
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05);
}

const SURFACES = ["background", "card", "header", "muted", "accent", "group-ok", "group-update", "group-critical", "popover"];
// The rows of the log view, which are on a card: a stripe, an error and a warning.
const LOG_ROWS = ["log-stripe", "log-error", "log-warning"];

describe.each([
  ["light", light],
  ["dark", dark],
])("%s theme", (_name, theme) => {
  test.each([...SURFACES, ...LOG_ROWS])("text and muted text are 7:1 or more on %s", (surface) => {
    const bg = theme[surface] ?? "";
    expect(contrast(theme.foreground ?? "", bg)).toBeGreaterThanOrEqual(7);
    expect(contrast(theme["muted-foreground"] ?? "", bg)).toBeGreaterThanOrEqual(7);
  });

  test.each(["background", "card", "popover"])("the input border is 3:1 or more on %s", (surface) => {
    expect(contrast(theme.input ?? "", theme[surface] ?? "")).toBeGreaterThanOrEqual(3);
  });

  test("a stripe of the log is easy to see", () => {
    expect(contrast(theme["log-stripe"] ?? "", theme.card ?? "")).toBeGreaterThanOrEqual(1.15);
  });

  test.each([
    ["log-error", "destructive"],
    ["log-warning", "warning"],
  ])("on %s, the bar is 3:1 or more and the level word is 4.5:1 or more", (row, word) => {
    expect(contrast(theme[`${row}-bar`] ?? "", theme[row] ?? "")).toBeGreaterThanOrEqual(3);
    expect(contrast(theme[word] ?? "", theme[row] ?? "")).toBeGreaterThanOrEqual(4.5);
  });
});

test("in dark mode, the popup surface is lighter than the cards, so that a popup stands out", () => {
  expect(dark.popover).not.toEqual(dark.card);
  expect(contrast(dark.popover ?? "", "#000000")).toBeGreaterThan(contrast(dark.card ?? "", "#000000"));
});
