import { screen } from "@testing-library/react";
import { expect, test } from "vitest";

test("a query waits longer than 1 second, because the first test of a file is slow on a busy computer", async () => {
  const text = document.createElement("p");
  text.textContent = "late";
  setTimeout(() => {
    document.body.append(text);
  }, 1200);

  expect(await screen.findByText("late")).toBeInTheDocument();
  text.remove();
});
