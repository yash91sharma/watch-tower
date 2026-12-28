// The answer to a ConfirmDialog.
import { screen, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";

/** Click a button in the open confirmation dialog. */
export async function answerDialog(user: UserEvent, title: string, button: string) {
  const dialog = await screen.findByRole("alertdialog", { name: title });
  await user.click(within(dialog).getByRole("button", { name: button }));
}
