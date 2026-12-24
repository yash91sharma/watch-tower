import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

// The Settings page opens its sections only on a click: open all of them first.
beforeEach(() => {
  openSettingsSections();
});

afterEach(() => {
  vi.restoreAllMocks();
});

const FILE = { format_version: 1, settings: {}, containers: [] };

let calls: { dryRun: string | null; body: unknown }[] = [];

beforeEach(() => {
  calls = [];
  server.use(
    http.post("*/api/config/import", async ({ request }) => {
      const dryRun = new URL(request.url).searchParams.get("dry_run");
      calls.push({ dryRun, body: await request.json() });
      return HttpResponse.json({
        dry_run: dryRun === "true",
        valid: true,
        settings: 8,
        containers_added: 1,
        containers_updated: 2,
        errors: [],
      });
    }),
  );
});

async function upload(text: string) {
  const user = userEvent.setup();
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "Export and import" }));
  await user.upload(section.getByLabelText("Config file"), new File([text], "wt.json", { type: "application/json" }));
  return { user, section };
}

test("export downloads the config file and shows an error on failure", async () => {
  let hits = 0;
  server.use(
    http.get("*/api/config/export", () => {
      hits += 1;
      return new HttpResponse('{"format_version":1}', {
        headers: { "Content-Disposition": 'attachment; filename="wt.json"' },
      });
    }),
  );
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:cfg");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

  const user = userEvent.setup();
  renderRoute("/settings");
  const button = await screen.findByRole("button", { name: "Export" });
  await user.click(button);
  expect(hits).toBe(1);

  server.use(http.get("*/api/config/export", () => new HttpResponse(null, { status: 500, statusText: "Server Error" })));
  await user.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("Server Error");
});

test("import sends the file to the dry run, shows the counts, then imports on confirm", async () => {
  const { user, section } = await upload(JSON.stringify(FILE));

  expect(await section.findByText("8 settings, 1 new container, 2 changed containers.")).toBeInTheDocument();
  expect(calls).toEqual([{ dryRun: "true", body: FILE }]);

  await user.click(section.getByRole("button", { name: "Import" }));

  expect(await section.findByText("Imported.")).toBeInTheDocument();
  expect(calls[1]).toEqual({ dryRun: "false", body: FILE });
});

test("cancel imports nothing", async () => {
  const { user, section } = await upload(JSON.stringify(FILE));
  await section.findByRole("button", { name: "Import" });

  await user.click(section.getByRole("button", { name: "Cancel" }));

  expect(section.queryByRole("button", { name: "Import" })).not.toBeInTheDocument();
  expect(calls).toHaveLength(1);
});

test("a bad file shows the dry run errors and no Import button", async () => {
  server.use(
    http.post("*/api/config/import", () =>
      HttpResponse.json({
        dry_run: true,
        valid: false,
        settings: 0,
        containers_added: 0,
        containers_updated: 0,
        errors: [{ field: "format_version", message: "Input should be 1" }],
      }),
    ),
  );
  const { section } = await upload(JSON.stringify({ format_version: 2 }));

  expect(await section.findByRole("alert")).toHaveTextContent("format_version: Input should be 1");
  expect(section.queryByRole("button", { name: "Import" })).not.toBeInTheDocument();
});

test("a file that is not JSON shows an error and sends nothing", async () => {
  const { section } = await upload("not json");

  expect(await section.findByRole("alert")).toHaveTextContent("The file is not JSON.");
  expect(calls).toEqual([]);
});

test("a file dialog closed with no file sends nothing", async () => {
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "Export and import" }));
  const input = section.getByLabelText("Config file");

  fireEvent.change(input, { target: { files: [] } });

  expect(calls).toEqual([]);
  expect(section.queryByRole("alert")).not.toBeInTheDocument();
});
