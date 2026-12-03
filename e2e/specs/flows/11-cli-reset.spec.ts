// Flow 11 (task 16.16): `wt reset-admin` in the WT container, then a WT restart: the app
// opens the setup page. The flow then sets up the admin again for the next flows.
import { expect, test } from "@playwright/test";

import { setUp, useSession, withVirtualAuthenticator } from "../../helpers/admin";
import { docker, restartWt, WT } from "../../helpers/stack";

useSession();

test("reset-admin deletes passkeys and a restart opens the setup page", async ({ context, page }) => {
  await withVirtualAuthenticator(context, page, async () => {
    await page.goto("/settings");
    const section = page.getByRole("region", { name: "Passkeys" });
    await section.getByLabel("Passkey name").fill("Reset Key");
    await section.getByRole("button", { name: "Add passkey" }).click();
    await expect(section.getByText("Reset Key")).toBeVisible();
  });

  const output = docker("exec", WT, "wt", "reset-admin");
  expect(output).toContain("Restart WT (docker restart wt)");
  await restartWt();

  // The old session and passkeys do not work any more, and there is no admin.
  await context.setExtraHTTPHeaders({});
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup$/);
  const tabToken = await setUp(page);
  await expect(page).toHaveURL(/\/$/);

  const passkeys = (
    await (
      await page.request.get("/api/passkeys", {
        headers: { Authorization: `Bearer ${tabToken}` },
      })
    ).json()
  ) as {
    passkeys: unknown[];
  };
  expect(passkeys.passkeys).toEqual([]);
});
