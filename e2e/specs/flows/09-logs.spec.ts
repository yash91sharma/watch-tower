// Flow 9 (task 16.14): the logs of wt_test_e2e_json (each second a JSON line, a warning with
// colors, and an error with a stack trace): live tail, levels, search, details, older lines,
// download and the way back.
import { readFileSync } from "node:fs";

import { expect, type Page, test } from "@playwright/test";

import { useSession } from "../../helpers/admin";

useSession();

const rows = (page: Page) => page.getByRole("log").locator("[data-index]");
const messages = (page: Page) => page.getByRole("log").locator('[data-part="message"]');

test.beforeEach(async ({ page }) => {
  await page.goto("/containers/wt_test_e2e_json/logs");
  await expect(page.getByRole("heading", { level: 1, name: "Logs: wt_test_e2e_json" })).toBeVisible();
  await expect(rows(page).first()).toBeVisible();
});

test("the live tail adds new lines, with a level and no color codes", async ({ page }) => {
  const last = await rows(page).last().textContent();
  await expect(rows(page).last()).not.toHaveText(last ?? "", { timeout: 10_000 });

  // The gray text after the message has the short fields of a JSON line.
  await expect(rows(page).filter({ hasText: /info.*tick.*n=\d+/ }).last()).toBeVisible();
  await expect(rows(page).filter({ hasText: /warn.*job \d+ is slow/ }).last()).toBeVisible();
  await expect(rows(page).filter({ hasText: /error.*error line \d+/ }).last()).toBeVisible();
  for (const text of await messages(page).allTextContents()) expect(text).not.toContain("[33m");
});

test("the legend hides a level and shows it again", async ({ page }) => {
  const errors = messages(page).filter({ hasText: /^error line \d+$/ });
  await expect(errors.first()).toBeVisible();

  await page.getByRole("button", { name: /^Error/ }).click();
  await expect(errors).toHaveCount(0);
  await expect(messages(page).filter({ hasText: /^tick$/ }).first()).toBeVisible();

  await page.getByRole("button", { name: /^Error/ }).click();
  await expect(errors.first()).toBeVisible();
});

test("search marks the matches, counts them and can show only them", async ({ page }) => {
  await page.getByLabel("Search").fill("ERROR LINE");

  // The live log starts at the newest match, not at the first one.
  await expect(page.getByText(/^(?!1 of)\d+ of \d+$/)).toBeVisible();
  await expect(page.getByRole("log").locator("mark").first()).toHaveText("error line");

  await page.getByRole("button", { name: "Only matches" }).click();
  await expect(page.getByRole("button", { name: "Only matches" })).toHaveAttribute("aria-pressed", "true");
  await expect(messages(page).filter({ hasText: /^tick$/ })).toHaveCount(0);
  for (const text of await messages(page).allTextContents()) expect(text).toMatch(/^error line \d+$/);
});

test("a stack trace is one closed row, and a click on a row shows its details", async ({ page }) => {
  // A search pauses the log, so that the rows stay in their place. The text is not in the stack
  // traces: a search opens the trace of its current match.
  await page.getByLabel("Search").fill("is slow");
  await page.getByRole("button", { name: "2 more lines" }).last().click();
  await expect(page.locator('[data-part="more"]')).toContainText("at run (/app/job.js:41:7)");

  await messages(page).filter({ hasText: /^tick$/ }).last().click();
  const details = page.locator('[data-part="details"]');
  await expect(details).toContainText("Stream");
  await expect(details).toContainText(/\{"level":"info","n":\d+,"msg":"tick"\}/);
});

test("older lines load above the first line until the start of the log", async ({ page }) => {
  const log = page.getByRole("log");
  // The page asks for older lines at each scroll near the start.
  await expect(async () => {
    await log.hover();
    await page.mouse.wheel(0, -100_000);
    await expect(log.getByText("Start of the log")).toBeVisible({ timeout: 500 });
  }).toPass({ timeout: 30_000 });

  await log.evaluate((element) => {
    element.scrollTop = 0;
  });
  // The list draws the first rows after the scroll.
  await expect(log.locator('[data-index="0"]')).toBeInViewport();
  // Not always the row 0: Docker reads stdout and stderr separately, so "error line 1" can be first.
  await messages(page).filter({ hasText: /^tick$/ }).first().click();
  await expect(page.locator('[data-part="details"]')).toContainText('{"level":"info","n":1,"msg":"tick"}');
});

test("download gives the full log as a text file", async ({ page }) => {
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download" }).click(),
  ]);

  expect(download.suggestedFilename()).toMatch(/^wt_test_e2e_json-\d{4}-\d{2}-\d{2}\.log$/);
  const text = readFileSync(await download.path(), "utf8");
  expect(text).toMatch(/^\S+ stdout \{"level":"info","n":1,"msg":"tick"\}$/m);
  expect(text).toMatch(/^\S+ stderr error line 1$/m);
});

test("the breadcrumb goes back to the container page", async ({ page }) => {
  await page.getByRole("navigation", { name: "Breadcrumb" }).getByRole("link", { name: "wt_test_e2e_json" }).click();

  await expect(page).toHaveURL(/\/containers\/wt_test_e2e_json$/);
  await expect(page.getByRole("heading", { level: 1, name: "wt_test_e2e_json" })).toBeVisible();
});
