import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { Button, buttonClass } from "@/components/ui/button";

test("Button renders a button with its variant", () => {
  render(<Button variant="outline">Save</Button>);

  const button = screen.getByRole("button", { name: "Save" });
  expect(button).toHaveAttribute("data-variant", "outline");
});

test("buttonClass styles a link with the button variant and size", () => {
  render(
    <a href="/settings" className={buttonClass({ variant: "ghost", size: "sm" })}>
      Settings
    </a>,
  );

  expect(screen.getByRole("link", { name: "Settings" })).toHaveClass("h-7");
});
