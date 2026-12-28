import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, test, vi } from "vitest";

import type { McpTokenItem } from "@/api/types";
import { answerDialog } from "@/test/confirm";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

// The Settings page opens its sections only on a click: open all of them first.
beforeEach(() => {
  openSettingsSections();
});

function spyClipboard(impl?: () => Promise<void>) {
  const spy = vi.spyOn(navigator.clipboard, "writeText");
  if (impl) {
    spy.mockImplementation(impl);
  }
  return spy;
}

test("shows MCP endpoint URL, copies it, and shows empty state", async () => {
  const user = userEvent.setup();
  const writeText = spyClipboard();
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "MCP" }));
  const expectedUrl = `${window.location.origin}/mcp`;
  expect(await section.findByText(expectedUrl)).toBeInTheDocument();
  expect(section.getByText(/No MCP tokens yet/)).toBeInTheDocument();
  expect(section.getByRole("button", { name: "Create token" })).toBeDisabled();

  await user.click(section.getByRole("button", { name: "Copy URL" }));
  expect(writeText).toHaveBeenCalledWith(expectedUrl);
  expect(await section.findByText("URL copied.")).toBeInTheDocument();
});

test("creates a token, shows the secret once, copies it, toggles logs, and removes it", async () => {
  let tokens: McpTokenItem[] = [];
  let createdBody: unknown;
  let patchedBody: unknown;

  server.use(
    http.get("*/api/mcp-tokens", () => HttpResponse.json({ endpoint_path: "/mcp", tokens })),
    http.post("*/api/mcp-tokens", async ({ request }) => {
      createdBody = await request.json();
      const item: McpTokenItem = {
        id: 1,
        label: "Open WebUI Home",
        token_prefix: "wtm_abc123",
        allow_logs: false,
        created: "2026-01-01T00:00:00Z",
        last_used: null,
      };
      tokens = [item];
      return HttpResponse.json({ token: item, secret: "wtm_abc123_full_secret" }, { status: 201 });
    }),
    http.patch("*/api/mcp-tokens/:id", async ({ request }) => {
      patchedBody = await request.json();
      tokens = tokens.map((item) => ({
        ...item,
        allow_logs: true,
        last_used: "2026-01-01T00:05:00Z",
      }));
      return HttpResponse.json(tokens[0]);
    }),
    http.delete("*/api/mcp-tokens/:id", () => {
      tokens = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );

  const user = userEvent.setup();
  const writeText = spyClipboard();
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "MCP" }));

  await user.type(await section.findByLabelText("Token name"), "Open WebUI Home");
  await user.click(section.getByRole("button", { name: "Create token" }));

  expect(createdBody).toEqual({ label: "Open WebUI Home", allow_logs: false });
  expect(await section.findByText("wtm_abc123_full_secret")).toBeInTheDocument();
  expect(section.getByText(/will not show it again/i)).toBeInTheDocument();
  expect(section.getByText("Metadata only")).toBeInTheDocument();
  expect(section.getByText(/Never used/)).toBeInTheDocument();

  await user.click(section.getByRole("button", { name: "Copy token" }));
  expect(writeText).toHaveBeenCalledWith("wtm_abc123_full_secret");
  expect(await section.findByText("Token copied.")).toBeInTheDocument();

  await user.click(section.getByRole("button", { name: "Done" }));
  expect(section.queryByText("wtm_abc123_full_secret")).not.toBeInTheDocument();

  const logToggle = section.getByRole("checkbox", { name: "Allow logs for Open WebUI Home" });
  expect(logToggle).not.toBeChecked();
  await user.click(logToggle);
  expect(patchedBody).toEqual({ allow_logs: true });
  expect(await section.findByText("Logs allowed")).toBeInTheDocument();
  expect(section.getByText(/Last used/)).toBeInTheDocument();

  // Cancel keeps the token.
  await user.click(section.getByRole("button", { name: "Remove Open WebUI Home" }));
  expect(await screen.findByText(/^Clients with this token stop working\./)).toBeInTheDocument();
  await answerDialog(user, "Remove Open WebUI Home?", "Cancel");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(section.getByText("Open WebUI Home")).toBeInTheDocument();

  await user.click(section.getByRole("button", { name: "Remove Open WebUI Home" }));
  await answerDialog(user, "Remove Open WebUI Home?", "Remove");
  expect(await section.findByText(/No MCP tokens yet/)).toBeInTheDocument();
});

test("creates a token with allow_logs checked and shows API or clipboard errors", async () => {
  server.use(
    http.post("*/api/mcp-tokens", () =>
      HttpResponse.json({ error: "Conflict", detail: "At most 20 MCP tokens can exist." }, { status: 409 }),
    ),
  );

  const user = userEvent.setup();
  spyClipboard(() => Promise.reject(new Error("denied")));
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "MCP" }));

  await user.click(await section.findByRole("button", { name: "Copy URL" }));
  expect(await section.findByText("Copy failed.")).toBeInTheDocument();

  await user.type(section.getByLabelText("Token name"), "Agent");
  await user.click(section.getByLabelText("Allow container logs"));
  await user.click(section.getByRole("button", { name: "Create token" }));

  expect(await section.findByRole("alert")).toHaveTextContent("At most 20 MCP tokens can exist.");
});

test("shows load error when /api/mcp-tokens fails", async () => {
  server.use(
    http.get("*/api/mcp-tokens", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "Cannot load MCP tokens." }, { status: 500 }),
    ),
  );
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "MCP" }));

  expect(await section.findByRole("alert")).toHaveTextContent("Cannot load MCP tokens.");
});

test("reauth-required 403 opens confirmation dialog and retries create and log toggle", async () => {
  let verified = false;
  let tokens: McpTokenItem[] = [];
  const reauthResponse = () =>
    HttpResponse.json(
      { error: "Forbidden", detail: "Confirm your identity to continue." },
      { status: 403, headers: { "X-WT-Reauth-Required": "true" } },
    );

  server.use(
    http.get("*/api/mcp-tokens", () => HttpResponse.json({ endpoint_path: "/mcp", tokens })),
    http.post("*/api/mcp-tokens", () => {
      if (!verified) return reauthResponse();
      const item: McpTokenItem = {
        id: 2,
        label: "Claude",
        token_prefix: "wtm_xyz789",
        allow_logs: false,
        created: "2026-01-01T00:00:00Z",
        last_used: null,
      };
      tokens = [item];
      return HttpResponse.json({ token: item, secret: "wtm_xyz789_secret" }, { status: 201 });
    }),
    http.patch("*/api/mcp-tokens/:id", () => {
      if (!verified) return reauthResponse();
      tokens = tokens.map((item) => ({ ...item, allow_logs: true }));
      return HttpResponse.json(tokens[0]);
    }),
    http.post("*/api/auth/reauth/password", () => {
      verified = true;
      return HttpResponse.json({
        expires_at: "2026-01-01T00:05:00Z",
        verified_until: "2026-01-01T00:05:00Z",
      });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "MCP" }));

  await user.type(await section.findByLabelText("Token name"), "Claude");
  await user.click(section.getByRole("button", { name: "Create token" }));

  const dialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  await user.type(dialog.getByLabelText("Password"), "a long admin password");
  await user.type(dialog.getByLabelText("TOTP code"), "123456");
  await user.click(dialog.getByRole("button", { name: "Confirm" }));

  expect(await section.findByText("wtm_xyz789_secret")).toBeInTheDocument();

  // Expire step-up window and toggle allow_logs -> dialog prompts and retries patch.
  verified = false;
  await user.click(section.getByRole("checkbox", { name: "Allow logs for Claude" }));
  const patchDialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  await user.type(patchDialog.getByLabelText("Password"), "a long admin password");
  await user.type(patchDialog.getByLabelText("TOTP code"), "123456");
  await user.click(patchDialog.getByRole("button", { name: "Confirm" }));

  expect(await section.findByText("Logs allowed")).toBeInTheDocument();
});
