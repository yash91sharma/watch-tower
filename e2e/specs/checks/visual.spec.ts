// Visual (task 16.19): screenshots of the main pages in light and dark mode, at desktop and
// phone width (the iphone project; pixel has the same width class, so it skips them).
// The baselines come from the Playwright image: bash e2e/run.sh --update-snapshots
// WT shows all containers on the host Docker, and they change from host to host. A mask hides
// their text, but not their size, which moves the page. So fixHostData gives the pages only the
// E2E group. Times, the footer (the version), and the metric values and charts are masked.
import { fileURLToPath } from "node:url";

import { expect, type Page, type Route, test } from "@playwright/test";

import { useSession, withSessionRequest } from "../../helpers/admin";
import { changeSettings, expandSettings } from "../../helpers/settings";

const MODES = ["light", "dark"] as const;

test.beforeEach(({}, testInfo) => {
  test.skip(testInfo.project.name.endsWith("-pixel"), "The iphone project covers the phone width");
});

// In WebKit, a request of the service worker does not go to page.route.
test.use({ serviceWorkers: "block" });

const E2E_GROUP = "wt_test_e2e";

/** Change the JSON of a GET answer of WT. */
async function changeAnswer<T>(route: Route, change: (data: T) => T): Promise<void> {
  if (route.request().method() !== "GET") {
    await route.fallback();
    return;
  }
  const response = await route.fetch();
  // An error answer (for example 401) stays as it is.
  if (!response.ok()) {
    await route.fulfill({ response });
    return;
  }
  await route.fulfill({ response, json: change((await response.json()) as T) });
}

/** Replace the values that come from the other containers on the host Docker. */
async function fixHostData(page: Page): Promise<void> {
  await page.route("**/api/containers", (route) =>
    changeAnswer<{ label: string }[]>(route, (groups) => groups.filter((group) => group.label === E2E_GROUP)),
  );
  await page.route(/\/api\/metrics\/overview(\?|$)/, (route) =>
    changeAnswer<object>(route, (overview) => ({
      ...overview,
      counts: { apps_label: "1 app", containers_label: "8 running of 8 containers" },
    })),
  );
  // It shows if a Traefik with an access log runs on the host.
  await page.route("**/api/settings", (route) =>
    changeAnswer<object>(route, (settings) => ({ ...settings, access_log: "No access log found. See the README." })),
  );
}

test.beforeEach(async ({ page }) => {
  await fixHostData(page);
});

// The pages get data all the time: a request can be open at the end of a test.
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

// The footer shows the app version: it changes at each version bump.
const footer = (page: Page) => page.getByRole("contentinfo");

// The logs page: one record of each level, and an error with a stack trace.
const LOG_RECORDS = [
  { level: "info", group: "Info", message: "start job 1" },
  { level: "debug", group: "Debug", message: "read 12 files" },
  { level: "warn", group: "Warning", message: "job 1 is slow: 2300 ms. This is more than the limit of 1000 ms for a job of this type" },
  { level: "error", group: "Error", message: "job 1 failed", stream: "stderr" },
  { level: "error", group: "Error", message: "    at run (/app/job.js:41:7)", stream: "stderr", continues: true },
  { level: null, group: "Other", message: "a line with no level" },
  { level: "info", group: "Info", message: "start job 2", summary: "type=thumbnail size=12" },
]
  .map((record, second) => {
    const time = `2026-01-02T03:04:0${String(second)}Z`;
    return { time, stream: "stdout", fields: {}, summary: "", text: record.message, continues: false, ...record };
  })
  .map((record) => `data: ${JSON.stringify(record)}\n\n`)
  .join("");

async function open(page: Page, path: string, heading: string, colorScheme: (typeof MODES)[number]) {
  await page.emulateMedia({ colorScheme });
  await page.goto(path);
  await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  await expect(page.getByText("Loading", { exact: false })).toHaveCount(0);
}

for (const colorScheme of MODES) {
  test(`login page, ${colorScheme}`, async ({ page }) => {
    await open(page, "/login", "Log in", colorScheme);

    await expect(page).toHaveScreenshot(`login-${colorScheme}.png`, { fullPage: true });
  });
}

test.describe("logged in", () => {
  useSession();

  // Keep screenshots deterministic regardless of host disk/CPU alerts, traffic and log alerts, or prior
  // notifications.
  test.beforeAll(async ({ browser }) => {
    await withSessionRequest(browser, async (request) => {
      await changeSettings(request, { alert_preset: "off", traffic_alert_preset: "off" });
      await request.delete("/api/notifications");
    });
  });

  test.afterAll(async ({ browser }) => {
    await withSessionRequest(browser, async (request) => {
      await changeSettings(request, { alert_preset: "medium", traffic_alert_preset: "medium" });
    });
  });

  for (const colorScheme of MODES) {
    test(`overview, ${colorScheme}`, async ({ page }) => {
      await open(page, "/", "Overview", colorScheme);
      const mask = [
        page.getByRole("region", { name: "Docker VM" }),
        page.getByRole("region", { name: "Apps" }),
        footer(page),
      ];

      // Only the screen, not the full page: the Docker VM and Apps sections show the top apps
      // of the host, so the page height changes (they are masked, their height is not).
      await expect(page).toHaveScreenshot(`overview-${colorScheme}.png`, { mask });
    });

    test(`apps, ${colorScheme}`, async ({ page }) => {
      // The group must fit in the window: else, Playwright puts the masks in the wrong place.
      await page.setViewportSize({ width: page.viewportSize()?.width ?? 1280, height: 1600 });
      await open(page, "/apps", "Apps", colorScheme);
      const group = page.getByRole("region", { name: E2E_GROUP });
      // The CPU and Memory columns (4 and 5), and the box of the sums in the group header
      // (it has a fixed width; the texts in it do not).
      const sums = group.getByText(/^CPU /).locator("xpath=..");
      const mask = [group.locator("td:nth-child(4), td:nth-child(5)"), sums];

      const stylePath = fileURLToPath(new URL("visual-apps.css", import.meta.url));

      await expect(group).toHaveScreenshot(`apps-${colorScheme}.png`, { mask, stylePath });
    });

    test(`container page, ${colorScheme}`, async ({ page }) => {
      await open(page, "/containers/wt_test_e2e_healthy", "wt_test_e2e_healthy", colorScheme);
      const events = page.getByRole("region", { name: "Events (last 30 days)" });
      const resources = page.getByRole("region", { name: "Resources" });
      // The time axis of the error lines chart changes at each run.
      const errors = page.getByRole("region", { name: "Errors", exact: true });
      await expect(resources.getByRole("heading", { name: "CPU" })).toBeVisible();

      await expect(page).toHaveScreenshot(`container-${colorScheme}.png`, {
        fullPage: true,
        mask: [events, resources, errors, footer(page)],
      });
    });

    test(`settings, ${colorScheme}`, async ({ page }) => {
      await open(page, "/settings", "Settings", colorScheme);
      await expandSettings(page);

      const stylePath = fileURLToPath(new URL("visual-settings.css", import.meta.url));
      await expect(page).toHaveScreenshot(`settings-${colorScheme}.png`, { fullPage: true, mask: [footer(page)], stylePath });
    });

    test(`logs page, ${colorScheme}`, async ({ page }) => {
      // The real lines change on each run: show fixed records.
      await page.route(/\/api\/containers\/wt_test_e2e_json\/logs\?/, (route) =>
        route.fulfill({ contentType: "text/event-stream", body: LOG_RECORDS }),
      );
      await open(page, "/containers/wt_test_e2e_json/logs", "Logs: wt_test_e2e_json", colorScheme);
      await expect(page.getByRole("log").locator("[data-index]")).toHaveCount(6);

      await expect(page).toHaveScreenshot(`logs-${colorScheme}.png`, { fullPage: true, mask: [footer(page)] });
    });

    test(`not found page, ${colorScheme}`, async ({ page }) => {
      await open(page, "/no/such/page", "Page not found", colorScheme);

      await expect(page).toHaveScreenshot(`not-found-${colorScheme}.png`, { fullPage: true, mask: [footer(page)] });
    });
  }
});
