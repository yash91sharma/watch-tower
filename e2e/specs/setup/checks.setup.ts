// Before the smoke, accessibility and PWA checks. They run in parallel and only read, so the
// changes of the WT state are here.
import { expect, test } from "@playwright/test";

import { withSessionRequest } from "../../helpers/admin";
import { ALERTS_ON, changeSettings } from "../../helpers/settings";

test("log in and wait for an active alert", async ({ browser }) => {
  // WT looks for alerts one time each minute.
  test.setTimeout(120_000);
  await withSessionRequest(browser, async (request) => {
    await changeSettings(request, ALERTS_ON);
    // So that the accessibility check of the Overview includes the alert banner.
    await expect
      .poll(
        async () => ((await (await request.get("/api/metrics/overview")).json()) as { active_alerts: unknown[] }).active_alerts.length,
        { timeout: 90_000 },
      )
      .toBeGreaterThan(0);
  });
});
