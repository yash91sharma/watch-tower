// Before the visual checks: alerts of the host and old notifications would change the screenshots.
import { test } from "@playwright/test";

import { withSessionRequest } from "../../helpers/admin";
import { ALERTS_OFF, changeSettings } from "../../helpers/settings";

test("turn off the alerts and clear the notifications", async ({ browser }) => {
  await withSessionRequest(browser, async (request) => {
    await changeSettings(request, ALERTS_OFF);
    await request.delete("/api/notifications");
  });
});
