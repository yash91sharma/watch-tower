import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { CheckboxField, Field, SelectField, TotpCodeField } from "@/components/ui/Field";

test("the field label names the input", () => {
  render(<Field label="Setup token" defaultValue="abc" />);

  expect(screen.getByLabelText("Setup token")).toHaveValue("abc");
});

test("CheckboxField connects its label and sends checked changes", async () => {
  const onChange = vi.fn();
  render(<CheckboxField label="Allow logs" checked={false} onChange={onChange} />);

  await userEvent.click(screen.getByLabelText("Allow logs"));
  expect(onChange).toHaveBeenCalledWith(true);
});

test("SelectField renders options, optional description and sends value changes", async () => {
  const onChange = vi.fn();
  render(
    <SelectField
      label="System alerts"
      value="medium"
      options={[
        { value: "off", label: "Off" },
        { value: "medium", label: "Medium" },
      ]}
      description="Balanced alerts."
      onChange={onChange}
    />,
  );

  expect(screen.getByText("Balanced alerts.")).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("System alerts"), "off");
  expect(onChange).toHaveBeenCalledWith("off");
});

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

test("on a touch screen, the input, select and checkbox are large enough to tap", () => {
  render(
    <>
      <Field label="Name" />
      <SelectField label="Level" value="a" options={[{ value: "a", label: "A" }]} onChange={vi.fn()} />
      <CheckboxField label="On" checked={false} onChange={vi.fn()} />
    </>,
  );

  expect(screen.getByLabelText("Name")).toHaveClass("pointer-coarse:h-11");
  expect(screen.getByLabelText("Level")).toHaveClass("pointer-coarse:h-11");
  expect(screen.getByLabelText("On")).toHaveClass("pointer-coarse:size-5");
});
