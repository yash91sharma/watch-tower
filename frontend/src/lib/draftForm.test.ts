import { act, renderHook } from "@testing-library/react";
import { expect, expectTypeOf, test } from "vitest";

import { toBody, toFormValues, useDraftForm } from "@/lib/draftForm";

test("toFormValues gives a text for each key, and an empty text for no value", () => {
  const values = toFormValues(["count", "on", "url", "missing"], { count: 3, on: false, url: null });

  expect(values).toEqual({ count: "3", on: "false", url: "", missing: "" });
});

test("toBody keeps the texts and has the type of the request body", () => {
  const body = toBody<{ count: number }>({ count: "3" });

  expectTypeOf(body).toEqualTypeOf<{ count: number }>();
  expect(body).toEqual({ count: "3" });
});

test("the form shows new saved values until the first change, and discard goes back to them", () => {
  const { result, rerender } = renderHook(({ saved }) => useDraftForm(saved), {
    initialProps: { saved: { a: "1", b: "2" } },
  });
  rerender({ saved: { a: "10", b: "2" } });
  expect(result.current.values).toEqual({ a: "10", b: "2" });
  expect(result.current.changed).toBe(false);

  act(() => {
    result.current.update("b", "3");
  });
  rerender({ saved: { a: "11", b: "2" } });
  expect(result.current.values).toEqual({ a: "10", b: "3" });
  expect(result.current.isChanged("b")).toBe(true);
  expect(result.current.changed).toBe(true);

  act(() => {
    result.current.discard();
  });
  expect(result.current.values).toEqual({ a: "11", b: "2" });
  expect(result.current.changed).toBe(false);
});

test("a value that is typed back to the saved value is not a change", () => {
  const { result } = renderHook(() => useDraftForm({ a: "1" }));

  act(() => {
    result.current.update("a", "2");
  });
  act(() => {
    result.current.update("a", "1");
  });

  expect(result.current.changed).toBe(false);
});
