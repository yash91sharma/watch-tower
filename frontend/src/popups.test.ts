// Every popup (popover or dialog) has the popup shadow and the popup surface, so that it is clear
// that it is above the page. Both come from the theme (index.css), with a value for light and dark.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "vitest";

// Vitest runs in frontend/.
const SRC = join(process.cwd(), "src");
const css = readFileSync(join(SRC, "index.css"), "utf8");
const DARK = "@media (prefers-color-scheme: dark) {";

const sources = readdirSync(SRC, { recursive: true, encoding: "utf8" })
  .filter((path) => path.endsWith(".tsx") && !path.endsWith(".test.tsx"))
  .map((path) => [path, readFileSync(join(SRC, path), "utf8")] as const);

/** The className of each popover and dialog content in the source files. */
const popups = sources.flatMap(([path, text]) =>
  [...text.matchAll(/<(?:Popover|Dialog|AlertDialog)\.Content[^]*?className=(?:\{cn\(\s*)?"([^"]*)"/g)].map((m) => ({ path, className: m[1] ?? "" })),
);

test("the theme has a popup shadow in light and in dark", () => {
  expect(css).toMatch(/--shadow-popup:\s*var\(--popup-shadow\);/);
  expect(css.slice(css.indexOf(":root {"), css.indexOf(DARK))).toMatch(/--popup-shadow:[^;]+;/);
  expect(css.slice(css.indexOf(DARK))).toMatch(/--popup-shadow:[^;]+;/);
});

test("every popup has the popup shadow and the popup surface", () => {
  expect(popups.length).toBeGreaterThanOrEqual(4);
  for (const popup of popups) {
    const classes = popup.className.split(/\s+/);
    expect(classes, popup.path).toContain("shadow-popup");
    expect(classes, popup.path).toContain("bg-popover");
  }
});
