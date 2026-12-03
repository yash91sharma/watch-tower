import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { Badge } from "@/components/ui/badge";

test("Badge renders a span with its variant", () => {
  render(<Badge variant="success">healthy</Badge>);

  const badge = screen.getByText("healthy");
  expect(badge.tagName).toBe("SPAN");
  expect(badge).toHaveAttribute("data-variant", "success");
});

test("Badge defaults to the outline variant", () => {
  render(<Badge>default</Badge>);

  expect(screen.getByText("default")).toHaveAttribute("data-variant", "outline");
});
