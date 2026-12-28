// The confirmation dialog of an action that the admin cannot undo.
import type { Page } from "@playwright/test";

/** Click a button in the open confirmation dialog. */
export async function answerDialog(page: Page, button: string): Promise<void> {
  await page.getByRole("alertdialog").getByRole("button", { name: button, exact: true }).click();
}
