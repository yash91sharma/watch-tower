import { expect, test } from "vitest";

import { containerLogsPath, containerPath } from "@/lib/paths";

test("the container page and its logs page", () => {
  expect(containerPath("web-1")).toBe("/containers/web-1");
  expect(containerLogsPath("web-1")).toBe("/containers/web-1/logs");
});

test("a name with URL characters stays one path part", () => {
  expect(containerPath("a/b?c")).toBe("/containers/a%2Fb%3Fc");
  expect(containerLogsPath("a#b")).toBe("/containers/a%23b/logs");
});
