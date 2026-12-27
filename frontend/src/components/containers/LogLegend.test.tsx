import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { LogLegend } from "@/components/containers/LogLegend";

const counts = { Error: 2, Warning: 1, Info: 1480, Debug: 0, Other: 3 };

test("the legend shows each level with its number of records", () => {
  render(<LogLegend counts={counts} hidden={new Set()} onToggle={vi.fn()} />);

  const buttons = screen.getAllByRole("button");
  expect(buttons.map((button) => button.textContent)).toEqual(["Error 2", "Warning 1", "Info 1,480", "Debug 0", "Other 3"]);
  for (const button of buttons) expect(button).toHaveAttribute("aria-pressed", "true");
});

test("a click hides or shows a level", async () => {
  const user = userEvent.setup();
  const onToggle = vi.fn();
  render(<LogLegend counts={counts} hidden={new Set(["Info"])} onToggle={onToggle} />);

  const info = screen.getByRole("button", { name: "Info 1,480" });
  expect(info).toHaveAttribute("aria-pressed", "false");
  expect(info).toHaveClass("line-through");
  await user.click(info);

  expect(onToggle).toHaveBeenCalledExactlyOnceWith("Info");
});
