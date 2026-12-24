// Flow 16: Per-tab session lock and 5-minute idle timeout.
// Verifies new-tab isolation, lock on reload with passkey return-to-route, RAM-only token,
// privacy cover on hide, and lock after session expiry.
import { expect, test } from "@playwright/test";

import { clearPasskeysAfterAll, logInOk, withVirtualAuthenticator } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";
import { ageSessions } from "../../helpers/stack";

clearPasskeysAfterAll();

test("new tab and reload require unlock, passkey returns to target route, and expiry locks open tab", async ({
  context,
  page,
}) => {
  await withVirtualAuthenticator(context, page, async () => {
    // 1. Log in on Tab 1 and add a passkey.
    await logInOk(page);
    await page.getByRole("link", { name: "Settings" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
    await expandSettings(page);

    const section = page.getByRole("region", { name: "Passkeys" });
    await section.getByLabel("Passkey name").fill("Lock Test Key");
    await section.getByRole("button", { name: "Add passkey" }).click();
    await expect(section.getByText("Lock Test Key")).toBeVisible();

    // Token stays strictly in RAM, never in sessionStorage or localStorage.
    const storageState = await page.evaluate(() => ({
      sessionKeys: Object.keys(sessionStorage),
      localKeys: Object.keys(localStorage),
    }));
    expect(storageState.sessionKeys).toEqual([]);
    expect(storageState.localKeys.join(",")).not.toMatch(/token|session/i);

    // 2. Open Tab 2 in the SAME browser context (shares wt_browser cookie, no RAM token).
    const tab2 = await context.newPage();
    await tab2.goto("/apps");
    await expect(tab2).toHaveURL(/\/login$/);
    await expect(tab2.getByRole("button", { name: "Use a passkey" })).toBeVisible();
    // Cookie alone without Bearer header is rejected by the backend (401).
    expect((await tab2.request.get("/api/containers")).status()).toBe(401);
    await tab2.close();

    // Tab 1 is unaffected and continues working with no prompt.
    await page.getByRole("link", { name: "Apps" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Apps" })).toBeVisible();

    // 3. Reloading Tab 1 locks immediately; auto-passkey unlocks and returns directly to /apps.
    await page.reload();
    await expect(page).toHaveURL(/\/apps$/);
    await expect(page.getByRole("heading", { level: 1, name: "Apps" })).toBeVisible();

    // 4. Privacy cover renders while hidden and lifts when returning before 5 minutes.
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await expect(page.getByTestId("privacy-cover")).toBeVisible();

    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: false });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await expect(page.getByTestId("privacy-cover")).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 1, name: "Apps" })).toBeVisible();

    // 5. Aging the session past 5 minutes locks the open tab on the next request / keepalive.
    // Turn off auto-passkey for this check so the virtual authenticator does not immediately re-unlock /login.
    await page.evaluate(() => {
      localStorage.removeItem("wt.autoPasskey");
    });
    ageSessions(1);
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
      Object.defineProperty(document, "hidden", { configurable: true, value: false });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await expect(page).toHaveURL(/\/login$/);
  });
});
