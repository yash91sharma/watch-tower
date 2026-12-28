// Flow 15: Passkeys (WebAuthn / FIDO2) on Settings and Login: register a passkey, log out,
// log in with one click, check `wt revoke-sessions` keeps the passkey, and remove it.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { clearPasskeysAfterAll, useSession, withVirtualAuthenticator } from "../../helpers/admin";
import { answerDialog } from "../../helpers/dialog";
import { expandSettings } from "../../helpers/settings";
import { clearPasskeys, docker, WT } from "../../helpers/stack";

useSession({ recentLogin: true });
clearPasskeysAfterAll();

test("register passkey, log in with one click, keep passkey across revoke-sessions, and remove it", async ({
  context,
  page,
}) => {
  await clearPasskeys(page.request);

  await withVirtualAuthenticator(context, page, async () => {
    await page.goto("/settings");
    await expandSettings(page);
    const section = page.getByRole("region", { name: "Passkeys" });
    await expect(section.getByText("No passkeys saved.")).toBeVisible();

    await section.getByLabel("Passkey name").fill("Pixel 10 Pro");
    await section.getByRole("button", { name: "Add passkey" }).click();
    await expect(section.getByText("Pixel 10 Pro")).toBeVisible();
    await expect(section.getByText(/Never used/)).toBeVisible();

    // Log out -> clear test extra headers so passkey login uses real browser RAM token.
    await page.getByRole("button", { name: "Log out" }).click();
    await context.setExtraHTTPHeaders({});
    await expect(page).toHaveURL(/\/login$/);
    const passkeyButton = page.getByRole("button", { name: "Use a passkey" });
    await expect(passkeyButton).toBeVisible();

    // Check accessibility on /login while the passkey button is shown.
    await page.addStyleTag({
      content: "*, *::before, *::after { transition: none !important; animation: none !important; }",
    });
    const axe = await new AxeBuilder({ page }).analyze();
    const serious = axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious).toEqual([]);

    // One-click passkey login opens Overview.
    await passkeyButton.click();
    await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();

    // `wt revoke-sessions` revokes the session. Auto-passkey unlocks and reopens Settings with no button click.
    const revokeOut = docker("exec", WT, "wt", "revoke-sessions");
    expect(revokeOut).toContain("All sessions are revoked.");
    await page.getByRole("link", { name: "Settings" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();

    // Settings now shows "Last used", and removing deletes the passkey.
    await expect(section.getByText(/Last used/)).toBeVisible();
    await section.getByRole("button", { name: "Remove Pixel 10 Pro" }).click();
    await answerDialog(page, "Remove");
    await expect(section.getByText("No passkeys saved.")).toBeVisible();
  });
});
