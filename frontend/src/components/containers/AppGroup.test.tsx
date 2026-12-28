import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { AppGroup } from "@/components/containers/AppGroup";

function group(fields: Partial<Parameters<typeof AppGroup>[0]> = {}) {
  return (
    <AppGroup label="media" count={2} open onToggle={() => undefined} {...fields}>
      <p>Body</p>
    </AppGroup>
  );
}

test("the card is a region with the group name, the count and the body", () => {
  render(group({ actions: <button type="button">Action</button> }));

  const region = screen.getByRole("region", { name: "media" });
  expect(region).toContainElement(screen.getByRole("heading", { level: 2, name: "media" }));
  expect(screen.getByText("2 containers")).toBeInTheDocument();
  expect(screen.getByText("Body")).toBeVisible();
  expect(screen.getByRole("button", { name: "Action" })).toBeInTheDocument();
});

test("the name button collapses the group: the header stays, the body goes", async () => {
  const user = userEvent.setup();
  const onToggle = vi.fn();
  const { rerender } = render(group({ onToggle }));

  await user.click(screen.getByRole("button", { name: "media" }));
  expect(onToggle).toHaveBeenCalledTimes(1);

  rerender(group({ open: false }));
  expect(screen.getByRole("button", { name: "media" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("Body")).not.toBeVisible();
  expect(screen.getByText("2 containers")).toBeInTheDocument();
});

test("the header shows the sums when the page gives them", () => {
  render(group({ sums: { cpu_label: "9.1% (1.0 core)", mem_label: "1.0 GiB" } }));

  expect(screen.getByText("CPU 9.1% (1.0 core)")).toBeInTheDocument();
  expect(screen.getByText("Memory 1.0 GiB")).toBeInTheDocument();
});

test("the header shows the number of unhealthy containers, also when the group is closed", () => {
  const { rerender } = render(group());
  expect(screen.queryByText(/unhealthy/)).not.toBeInTheDocument();

  rerender(group({ open: false, unhealthy: "1 unhealthy" }));

  expect(screen.getByText("1 unhealthy")).toBeVisible();
  expect(screen.getByText("1 unhealthy")).toHaveAttribute("data-variant", "destructive");
});

test("the header says which updates the group has, and how many containers exited", () => {
  const { rerender } = render(group({ open: false, update: "critical", updateLabel: "1 critical update", exited: "1 exited" }));

  expect(screen.getByText("1 critical update")).toHaveAttribute("data-variant", "destructive");
  // Not red: a container can exit because its job is done.
  expect(screen.getByText("1 exited")).toHaveAttribute("data-variant", "outline");

  rerender(group({ open: false, update: "update", updateLabel: "2 updates" }));

  expect(screen.getByText("2 updates")).toHaveAttribute("data-variant", "info");
  expect(screen.queryByText(/exited/)).not.toBeInTheDocument();
});

test("the heading level and the update tint come from the page", () => {
  const { rerender } = render(group({ headingLevel: 3 }));
  expect(screen.getByRole("heading", { level: 3, name: "media" })).toBeInTheDocument();
  expect(screen.getByRole("heading").parentElement).not.toHaveClass("bg-group-critical");

  rerender(group({ update: "critical" }));
  expect(screen.getByRole("heading").parentElement).toHaveClass("bg-group-critical");
});

test("focus scrolls the card into view", () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  render(group({ focus: true }));

  expect(scroll).toHaveBeenCalledTimes(1);
});
