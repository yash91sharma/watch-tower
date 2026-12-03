import { http, HttpResponse } from "msw";
import { afterEach, expect, test, vi } from "vitest";

import { ApiError, onUnauthorized } from "@/api/client";
import { downloadFile } from "@/lib/download";
import { clearTabToken, setTabToken } from "@/lib/sessionLock";
import { server } from "@/test/server";

afterEach(() => {
  clearTabToken();
  onUnauthorized(() => undefined);
  vi.restoreAllMocks();
});

test("downloadFile sends Bearer token, uses Content-Disposition filename, and cleans up object URL", async () => {
  setTabToken("dl-tok");
  let seenAuth: string | null = null;
  server.use(
    http.get("*/api/config/export", ({ request }) => {
      seenAuth = request.headers.get("authorization");
      return new HttpResponse('{"ok":true}', {
        headers: {
          "Content-Type": "application/json",
          "Content-Disposition": 'attachment; filename="wt-config.json"',
        },
      });
    }),
  );
  const createUrl = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:wt-test");
  const revokeUrl = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  let clickedDownload = "";
  let clickedHref = "";
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clickedDownload = this.download;
    clickedHref = this.href;
  });

  await downloadFile("/api/config/export", "fallback.json");

  expect(seenAuth).toBe("Bearer dl-tok");
  expect(createUrl).toHaveBeenCalledTimes(1);
  expect(clickedDownload).toBe("wt-config.json");
  expect(clickedHref).toBe("blob:wt-test");
  expect(revokeUrl).toHaveBeenCalledWith("blob:wt-test");
});

test("downloadFile uses fallback filename when Content-Disposition is missing or has no filename", async () => {
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:log");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  let clickedDownload = "";
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clickedDownload = this.download;
  });

  server.use(http.get("*/api/containers/web/logs.txt", () => new HttpResponse("hello\n")));
  await downloadFile("/api/containers/web/logs.txt", "web.log");
  expect(clickedDownload).toBe("web.log");

  server.use(
    http.get("*/api/containers/web/logs.txt", () =>
      new HttpResponse("hello\n", { headers: { "Content-Disposition": "attachment" } }),
    ),
  );
  await downloadFile("/api/containers/web/logs.txt", "web2.log");
  expect(clickedDownload).toBe("web2.log");
});

test("downloadFile triggers onUnauthorized on 401 and throws ApiError on other HTTP errors", async () => {
  const unauthorized = vi.fn();
  onUnauthorized(unauthorized);
  server.use(http.get("*/api/config/export", () => new HttpResponse(null, { status: 401 })));

  await downloadFile("/api/config/export", "wt.json");
  expect(unauthorized).toHaveBeenCalledTimes(1);

  server.use(http.get("*/api/config/export", () => new HttpResponse(null, { status: 500, statusText: "Server Error" })));
  await expect(downloadFile("/api/config/export", "wt.json")).rejects.toMatchObject({
    status: 500,
    message: "Server Error",
  });
  await expect(downloadFile("/api/config/export", "wt.json")).rejects.toBeInstanceOf(ApiError);
});
