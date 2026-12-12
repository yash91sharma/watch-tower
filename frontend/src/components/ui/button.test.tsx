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

test("on a touch screen, a button is 44px high (40px for the xs sizes)", () => {
  expect(buttonClass()).toContain("pointer-coarse:h-11");
  expect(buttonClass({ size: "sm" })).toContain("pointer-coarse:h-11");
  expect(buttonClass({ size: "xs" })).toContain("pointer-coarse:h-10");
  expect(buttonClass({ size: "icon-sm" })).toContain("pointer-coarse:size-11");
  expect(buttonClass({ size: "icon-xs" })).toContain("pointer-coarse:size-10");
  // A mouse keeps the small sizes.
  expect(buttonClass({ size: "sm" })).toContain("h-7");
});

test("each variant shows a tap with a color (a touch screen has no hover)", () => {
  for (const variant of ["default", "outline", "secondary", "ghost", "destructive"] as const) {
    expect(buttonClass({ variant }), variant).toMatch(/(^| )active:bg-/);
  }
});
