import { expectTypeOf, test } from "vitest";

import type { ConfigImportBody, DockerEvent, HistoryView, LogRecord, MetricsEvent, OverviewSort } from "@/api/types";

test("the query and body types follow the API schema", () => {
  expectTypeOf<OverviewSort>().toEqualTypeOf<"name" | "cpu" | "memory">();
  expectTypeOf<HistoryView>().toEqualTypeOf<"total" | "by_app">();
  expectTypeOf<ConfigImportBody>().toBeUnknown();
});

test("the SSE data types come from the API schema", () => {
  expectTypeOf<DockerEvent>().toEqualTypeOf<{ connected: boolean }>();
  expectTypeOf<MetricsEvent>().toEqualTypeOf<{ kind: "current" | "history" }>();
  expectTypeOf<LogRecord>().toEqualTypeOf<{
    time: string | null;
    stream: "stdout" | "stderr";
    level: "error" | "warn" | "info" | "debug" | "trace" | "fatal" | null;
    group: "Error" | "Warning" | "Info" | "Debug" | "Other";
    message: string;
    fields: Record<string, string>;
    summary: string;
    text: string;
    continues: boolean;
  }>();
});
