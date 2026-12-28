// Smoke (tasks 16.5 and 18.1): the main pages work on each browser and size. Read-only:
// it runs after the flows, with their admin.
import { expect, test } from "@playwright/test";

import { useSession } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";

test("the login page shows its form", async ({ page }) => {
  await page.goto("/login");

  await expect(page.getByLabel("Password", { exact: true })).toBeVisible();
  await expect(page.getByLabel("TOTP code")).toBeVisible();
  await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
});

test("with no session, the app opens the login page", async ({ page }) => {
  await page.goto("/settings");

  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { level: 1, name: "Log in" })).toBeVisible();
});

test("with no session, the data routes give 401 and health gives 200", async ({ request }) => {
  expect((await request.get("/api/health")).status()).toBe(200);
  for (const path of ["/api/containers", "/api/settings", "/api/config/export"]) {
    expect((await request.get(path)).status(), path).toBe(401);
  }
});

test("the app sends the security headers", async ({ request }) => {
  const headers = (await request.get("/login")).headers();

  expect(headers["content-security-policy"]).toBeTruthy();
  expect(headers["x-content-type-options"]).toBe("nosniff");
});

test.describe("logged in", () => {
  useSession();

  test("the list shows the E2E group", async ({ page }) => {
    await page.goto("/apps");

    const group = page.getByRole("region", { name: "wt_test_e2e" });
    await expect(group.getByRole("link", { name: "wt_test_e2e_healthy", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Check now", exact: true })).toBeVisible();
  });

  test("on a phone, the app table scrolls to the side and the name stays in view", async ({ page }) => {
    test.skip((page.viewportSize()?.width ?? 0) >= 640, "Only a phone is narrower than the table");
    await page.goto("/apps");

    const group = page.getByRole("region", { name: "wt_test_e2e" });
    const name = group.getByRole("link", { name: "wt_test_e2e_healthy", exact: true });
    await expect(name).toBeVisible();
    const scroller = group.locator('[data-slot="table-container"]');
    // Other host projects can come before the E2E group: scroll the page to the table first.
    await scroller.scrollIntoViewIfNeeded();
    await scroller.evaluate((element) => {
      element.scrollLeft = element.scrollWidth;
    });

    await expect(group.getByRole("columnheader", { name: "Update" })).toBeInViewport();
    await expect(group.getByRole("columnheader", { name: "Version" })).toBeVisible();
    // The table scrolled, and the sticky name cell stays at the left edge of the scroll box.
    expect(await scroller.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
    const nameBox = await name.boundingBox();
    const scrollerBox = await scroller.boundingBox();
    expect(Math.abs((nameBox?.x ?? -1) - (scrollerBox?.x ?? 0))).toBeLessThan(60);
  });

  test("on a phone, the app list of the Overview fits the screen", async ({ page }) => {
    test.skip((page.viewportSize()?.width ?? 0) >= 640, "Only a phone has the narrow list");
    await page.goto("/");

    const group = page.getByRole("region", { name: "Apps" }).getByRole("region", { name: "wt_test_e2e", exact: true });
    const scroller = group.locator('[data-slot="table-container"]');
    const memory = group.getByRole("columnheader", { name: "Memory" });
    await expect(memory).toBeVisible();
    // The last column ends at the right edge of the list. The list can be higher than the screen.
    const memoryBox = await memory.boundingBox();
    const scrollerBox = await scroller.boundingBox();
    const right = (box: typeof memoryBox) => (box ? box.x + box.width : NaN);
    expect(right(memoryBox)).toBeCloseTo(right(scrollerBox), 0);
    // Nothing to scroll to the side.
    expect(await scroller.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  });

  test.describe("with a fake answer", () => {
    // In WebKit, a request of the service worker does not go to page.route.
    test.use({ serviceWorkers: "block" });

    test("on a phone, the text of a top error has the full width", async ({ page }) => {
      test.skip((page.viewportSize()?.width ?? 0) >= 640, "Only a phone has the narrow list");
      const time = new Date().toISOString();
      const error = {
        text: "Failed to generate the thumbnail for asset <*>: input buffer has an unsupported image format",
        source: "log",
        count: 1204,
        first_seen: time,
        last_seen: time,
        new: true,
        logs_path: "/containers/wt_test_e2e_healthy/logs",
      };
      await page.route("**/api/metrics/containers/*/errors?*", async (route) => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...((await response.json()) as object), top: [error] } });
      });
      await page.goto("/containers/wt_test_e2e_healthy");

      const table = page.getByRole("table", { name: "Top errors" });
      const text = table.getByRole("cell", { name: error.text });
      await expect(table.getByRole("link", { name: "Show lines" })).toBeVisible();
      const tableBox = await table.boundingBox();
      const textBox = await text.boundingBox();
      expect(textBox?.width).toBe(tableBox?.width);
      await page.unrouteAll({ behavior: "ignoreErrors" });
    });

    test("on a phone, the newest line of the live log is above the tab bar", async ({ page }) => {
      const { width, height } = page.viewportSize() ?? { width: 0, height: 0 };
      test.skip(width >= 768 || height < 800, "Only for the phone of the admin: a smaller screen has no room for the log");
      const lines = Array.from({ length: 100 }, (_, index) => {
        const text = `line ${String(index)}`;
        const time = new Date(Date.UTC(2026, 0, 2, 3, 4, 0, index)).toISOString();
        return `data: ${JSON.stringify({ time, stream: "stdout", level: "info", group: "Info", message: text, summary: "", fields: {}, text, continues: false })}\n\n`;
      });
      await page.route(/\/api\/containers\/wt_test_e2e_json\/logs\?/, (route) =>
        route.fulfill({ contentType: "text/event-stream", body: lines.join("") }),
      );
      await page.goto("/containers/wt_test_e2e_json/logs");

      const newest = page.getByRole("log").getByText("line 99", { exact: true });
      await expect(newest).toBeVisible();
      const lineBox = await newest.boundingBox();
      const tabBar = await page.getByRole("navigation", { name: "Main" }).boundingBox();
      expect((lineBox?.y ?? Infinity) + (lineBox?.height ?? 0)).toBeLessThanOrEqual(tabBar?.y ?? 0);
      await page.unrouteAll({ behavior: "ignoreErrors" });
    });

    test("the connection banner stays in view after a scroll", async ({ page }) => {
      await page.route("**/api/stream", (route) => route.abort());
      await page.goto("/");

      const banner = page.getByText("Watch Tower is not connected. Trying again…");
      await expect(banner).toBeVisible();
      await expect(page.getByRole("region", { name: "Apps" })).toBeVisible();
      await page.evaluate(() => {
        window.scrollTo(0, 800);
      });

      expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(300);
      await expect(banner).toBeInViewport({ ratio: 1 });
      await page.unrouteAll({ behavior: "ignoreErrors" });
    });
  });

  test("a container page shows its parts", async ({ page }) => {
    await page.goto("/apps");
    await page.getByRole("main").getByRole("link", { name: "wt_test_e2e_old_a", exact: true }).click();

    await expect(page.getByRole("heading", { level: 1, name: "wt_test_e2e_old_a" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Release source" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Update" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Events (last 30 days)" })).toBeVisible();
  });

  test("the logs page shows live lines", async ({ page }) => {
    await page.goto("/containers/wt_test_e2e_json");
    await page.getByRole("main").getByRole("link", { name: "Logs" }).click();

    await expect(page.getByRole("heading", { level: 1, name: "Logs: wt_test_e2e_json" })).toBeVisible();
    await expect(page.getByRole("log").locator("[data-index]").first()).toBeVisible();
  });

  test("the sidebar marks the open page and opens another container", async ({ page }) => {
    await page.goto("/containers/wt_test_e2e_json/logs");
    // On a small screen the sidebar is closed until the admin opens it.
    if ((page.viewportSize()?.width ?? 0) < 768) await page.getByRole("button", { name: "Sidebar" }).click();
    const sidebar = page.getByRole("navigation", { name: "Container list" });

    await expect(sidebar.getByRole("link", { name: "Logs" })).toHaveAttribute("aria-current", "page");
    await sidebar.getByRole("link", { name: "wt_test_e2e_healthy" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "wt_test_e2e_healthy" })).toBeVisible();
  });

  test("the latest tag shows 'no check'", async ({ page }) => {
    await page.goto("/apps");

    const row = page.getByRole("row").filter({ has: page.getByRole("link", { name: "wt_test_e2e_latest" }) });
    await expect(row.getByText("no check")).toBeVisible();
  });

  test("the excluded container is not in the list", async ({ page }) => {
    await page.goto("/apps");

    await expect(page.getByRole("main").getByRole("link", { name: "wt_test_e2e_healthy", exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "wt_test_e2e_excluded" })).toHaveCount(0);
  });

  test("the settings page shows its form and export", async ({ page }) => {
    await page.goto("/settings");
    await expandSettings(page);

    await expect(page.getByLabel("Check interval (hours)", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save", exact: true }).first()).toBeVisible();
    await expect(page.getByRole("region", { name: "Export and import" })).toBeVisible();
  });

  test("the log search finds a line", async ({ page }) => {
    await page.goto("/containers/wt_test_e2e_json/logs");
    await expect(page.getByRole("log").locator("[data-index]").first()).toBeVisible();

    await page.getByLabel("Search").fill("zz-no-such-text-zz");

    await expect(page.getByText("No match")).toBeVisible();
  });

  test("an unknown path shows the not found page", async ({ page }) => {
    await page.goto("/no/such/page");

    await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
    await page.getByRole("link", { name: "Open the home page" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  });
});
