import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { TotpCodeField } from "@/components/shell/TotpCodeField";

test("the TOTP code field asks for a one-time code with the number keyboard", async () => {
  const onChange = vi.fn();
  render(<TotpCodeField value="" onChange={onChange} />);
  const input = screen.getByLabelText("TOTP code");

  expect(input).toHaveAttribute("inputmode", "numeric");
  expect(input).toHaveAttribute("autocomplete", "one-time-code");
  expect(input).toBeRequired();
  await userEvent.type(input, "1");
  expect(onChange).toHaveBeenCalledWith("1");
});
