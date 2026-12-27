import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { Select, type SelectOption } from "@/components/ui/select";

type Size = "s" | "l";
const OPTIONS: SelectOption<Size>[] = [
  { value: "s", label: "Small" },
  { value: "l", label: "Large" },
];

test("Select shows the label of the value and gives the new value with its type", async () => {
  const onChange = vi.fn<(value: Size) => void>();
  render(<Select aria-label="Size" value="s" options={OPTIONS} onChange={onChange} />);
  const select = screen.getByRole("combobox", { name: "Size" });
  expect(select).toHaveDisplayValue("Small");
  await userEvent.selectOptions(select, "Large");
  expect(onChange).toHaveBeenCalledExactlyOnceWith("l");
});
