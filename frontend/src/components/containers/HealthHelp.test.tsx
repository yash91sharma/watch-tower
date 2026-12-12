import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { HealthHelp } from "@/components/containers/HealthHelp";

async function open() {
  const user = userEvent.setup();
  render(<HealthHelp />);
  await user.click(screen.getByRole("button", { name: "What the health badges mean" }));
  return { user, help: await screen.findByRole("dialog", { name: "Health badges" }) };
}

test("the (i) button opens a list of each badge with one sentence", async () => {
  const { help } = await open();

  const rows = within(help)
    .getAllByRole("listitem")
    .map((row) => row.querySelector<HTMLElement>("[data-slot=badge]"))
    .map((badge) => [badge?.textContent, badge?.dataset.variant]);
  expect(rows).toEqual([
    ["Up", "success"],
    ["Uptime pending", "warning"],
    ["Down", "destructive"],
    ["healthy", "success"],
    ["starting", "warning"],
    ["unhealthy", "destructive"],
    ["no healthcheck", "outline"],
    ["not running", "outline"],
  ]);
  expect(help).toHaveTextContent("With an uptime URL");
  expect(help).toHaveTextContent("With no uptime URL");
  expect(help).toHaveTextContent("users can open the app");
});

test("Escape closes the list", async () => {
  const { user } = await open();

  await user.keyboard("{Escape}");

  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
