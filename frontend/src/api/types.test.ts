import { expectTypeOf, test } from "vitest";

import type { ConfigImportBody, HistoryView, OverviewSort } from "@/api/types";

test("the query and body types follow the API schema", () => {
  expectTypeOf<OverviewSort>().toEqualTypeOf<"name" | "cpu" | "memory">();
  expectTypeOf<HistoryView>().toEqualTypeOf<"total" | "by_app">();
  expectTypeOf<ConfigImportBody>().toBeUnknown();
});
