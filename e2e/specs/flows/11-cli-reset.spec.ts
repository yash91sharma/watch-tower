// Flow 11 (task 16.16): `wt reset-admin` in the WT container, then a WT restart: the app
// opens the setup page. The flow then sets up the admin again for the next flows.
import { expect, test } from "@playwright/test";

import { setUp, useSession, withVirtualAuthenticator } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";
import { BASE_URL, docker, restartWt, WT } from "../../helpers/stack";

useSession({ recentLogin: true });

test("reset-admin deletes passkeys and MCP tokens and a restart opens the setup page", async ({
  context,
  page,
  playwright,
}) => {
  await withVirtualAuthenticator(context, page, async () => {
    await page.goto("/settings");
    await expandSettings(page);
    const section = page.getByRole("region", { name: "Passkeys" });
    await section.getByLabel("Passkey name").fill("Reset Key");
    await section.getByRole("button", { name: "Add passkey" }).click();
    await expect(section.getByText("Reset Key")).toBeVisible();
  });

  const mcpCreate = await page.request.post("/api/mcp-tokens", {
    data: { label: "Reset MCP Token", allow_logs: false },
  });
  expect(mcpCreate.status()).toBe(201);
  const { secret: oldMcpSecret } = (await mcpCreate.json()) as { secret: string };

  const output = docker("exec", WT, "wt", "reset-admin");
  expect(output).toContain("Restart WT (docker restart wt)");
  await restartWt();

  // The old session, passkeys, and MCP tokens do not work any more, and there is no admin.
  const mcpClient = await playwright.request.newContext({
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
    storageState: { cookies: [], origins: [] },
  });
  try {
    const oldMcp = await mcpClient.post("/mcp", {
      headers: { Authorization: `Bearer ${oldMcpSecret}` },
      data: { jsonrpc: "2.0", id: 1, method: "ping" },
    });
    expect(oldMcp.status()).toBe(401);
  } finally {
    await mcpClient.dispose();
  }

  await context.setExtraHTTPHeaders({});
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup$/);
  const tabToken = await setUp(page);
  await expect(page).toHaveURL(/\/$/);

  const passkeys = (
    await (
      await page.request.get("/api/passkeys", {
        headers: { Authorization: `Bearer ${tabToken}` },
      })
    ).json()
  ) as {
    passkeys: unknown[];
  };
  expect(passkeys.passkeys).toEqual([]);

  const mcpTokens = (
    await (
      await page.request.get("/api/mcp-tokens", {
        headers: { Authorization: `Bearer ${tabToken}` },
      })
    ).json()
  ) as {
    tokens: unknown[];
  };
  expect(mcpTokens.tokens).toEqual([]);
});
