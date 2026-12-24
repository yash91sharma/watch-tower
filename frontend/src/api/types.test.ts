import { expectTypeOf, test } from "vitest";

import type { ConfigImportBody, DockerEvent, HistoryView, LogLineEvent, MetricsEvent, OverviewSort } from "@/api/types";

test("the query and body types follow the API schema", () => {
  expectTypeOf<OverviewSort>().toEqualTypeOf<"name" | "cpu" | "memory">();
  expectTypeOf<HistoryView>().toEqualTypeOf<"total" | "by_app">();
  expectTypeOf<ConfigImportBody>().toBeUnknown();
});

test("the SSE data types come from the API schema", () => {
  expectTypeOf<DockerEvent>().toEqualTypeOf<{ connected: boolean }>();
  expectTypeOf<MetricsEvent>().toEqualTypeOf<{ kind: "current" | "history" }>();
  expectTypeOf<LogLineEvent>().toEqualTypeOf<{
    time: string | null;
    stream: "stdout" | "stderr";
    text: string;
    level: "error" | "warn" | "info" | "debug" | "trace" | "fatal" | null;
  }>();
});
