import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { LogStart } from "@/components/containers/LogStart";

test.each([
  ["more", "Load older lines"],
  ["failed", "Try again"],
] as const)("with the state %s, the button %s loads older lines", async (start, name) => {
  const user = userEvent.setup();
  const onLoad = vi.fn();
  render(<LogStart start={start} onLoad={onLoad} />);

  await user.click(screen.getByRole("button", { name }));

  expect(onLoad).toHaveBeenCalledTimes(1);
  expect(screen.queryAllByText("WT cannot load older lines.")).toHaveLength(start === "failed" ? 1 : 0);
});

test.each([
  ["loading", "Loading older lines…"],
  ["end", "Start of the log"],
  ["full", "The page shows max 10,000 lines. For older lines, use Download."],
] as const)("with the state %s, there is a text and no button", (start, text) => {
  render(<LogStart start={start} onLoad={vi.fn()} />);

  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});
