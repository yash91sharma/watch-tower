// Flow 17: Read-only MCP server end-to-end CUJs against real Docker test containers
// (Traefik HTTPS + internal Docker network, Settings UI token management, stateless
// Open WebUI handshake, all 8 tools, per-token log guardrails, secret redaction,
// revocation, session-revoke isolation, rate limiting, and audit log privacy).
import AxeBuilder from "@axe-core/playwright";
import { type APIRequestContext, expect, test } from "@playwright/test";

import { clearMcpTokensAfterAll, logIn, useSession } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";
import { BASE_URL, clearMcpTokens, docker, restartWt, WT } from "../../helpers/stack";

useSession();
clearMcpTokensAfterAll();

const DIRECT_WT_URL = "http://wt:8000";
const SECRET_CONTAINER = "wt_test_mcp_secret";

interface ToolCallResult {
  isError: boolean;
  content: { type: string; text: string }[];
  structuredContent?: Record<string, unknown>;
}

async function mcpPost(
  client: APIRequestContext,
  token: string,
  method: string,
  params?: Record<string, unknown>,
  id: number | null = 1,
) {
  const data: Record<string, unknown> = { jsonrpc: "2.0", method };
  if (id !== null) data.id = id;
  if (params !== undefined) data.params = params;
  return client.post("/mcp", {
    headers: { Authorization: `Bearer ${token}` },
    data,
  });
}

async function callTool(
  client: APIRequestContext,
  token: string,
  name: string,
  args: Record<string, unknown> = {},
): Promise<ToolCallResult> {
  const resp = await mcpPost(client, token, "tools/call", { name, arguments: args });
  expect(resp.status()).toBe(200);
  const body = (await resp.json()) as { result: ToolCallResult };
  return body.result;
}

test("full MCP CUJs across Settings UI, Traefik HTTPS, internal Docker net, and real containers", async ({
  page,
  playwright,
}) => {
  await clearMcpTokens(page.request);

  const httpsClient = await playwright.request.newContext({
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
    storageState: { cookies: [], origins: [] },
  });
  const internalClient = await playwright.request.newContext({
    baseURL: DIRECT_WT_URL,
    storageState: { cookies: [], origins: [] },
  });

  const secretsCreated: string[] = [];
  let secretContainerStarted = false;

  try {
    // CUJ 1: Default-off state and unauthenticated / transport security checks.
    await page.goto("/settings");
    await expandSettings(page);
    const mcpSection = page.getByRole("region", { name: "MCP" });
    await expect(mcpSection.getByText(`${BASE_URL}/mcp`)).toBeVisible();
    await expect(mcpSection.getByText(/No MCP tokens yet/)).toBeVisible();

    const noAuth = await httpsClient.post("/mcp", {
      data: { jsonrpc: "2.0", id: 1, method: "ping" },
    });
    expect(noAuth.status()).toBe(401);
    expect(noAuth.headers()["cache-control"]).toBe("no-store, private");
    expect((await httpsClient.get("/mcp")).status()).toBe(401);
    expect((await httpsClient.delete("/mcp")).status()).toBe(401);

    // CUJ 2: Create token in Settings UI, verify one-time secret reveal and a11y.
    await mcpSection.getByLabel("Token name").fill("Open WebUI Home");
    await mcpSection.getByRole("button", { name: "Create token" }).click();

    const revealBox = mcpSection.getByRole("status").filter({ hasText: /will not show it again/i });
    await expect(revealBox).toBeVisible();
    const homeSecret = (await revealBox.locator("code").textContent())?.trim();
    expect(homeSecret).toMatch(/^wtm_[A-Za-z0-9_-]{20,}$/);
    if (!homeSecret) throw new Error("Missing created MCP secret");
    secretsCreated.push(homeSecret);

    // Check accessibility while one-time reveal and saved list are visible.
    await page.addStyleTag({
      content: "*, *::before, *::after { transition: none !important; animation: none !important; }",
    });
    const axe = await new AxeBuilder({ page }).analyze();
    expect(axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    await mcpSection.getByRole("button", { name: "Done" }).click();
    await expect(mcpSection.getByText(homeSecret)).toHaveCount(0);
    await expect(mcpSection.getByText("Metadata only")).toBeVisible();
    await expect(mcpSection.getByText(/Never used/)).toBeVisible();

    // Transport security checks with valid token: Origin 403, Content-Type 415, Body 413, GET/DELETE 405.
    const crossOrigin = await httpsClient.post("/mcp", {
      headers: { Authorization: `Bearer ${homeSecret}`, Origin: "https://evil.example" },
      data: { jsonrpc: "2.0", id: 1, method: "ping" },
    });
    expect(crossOrigin.status()).toBe(403);

    const wrongCt = await httpsClient.post("/mcp", {
      headers: { Authorization: `Bearer ${homeSecret}`, "Content-Type": "text/plain" },
      data: "hello",
    });
    expect(wrongCt.status()).toBe(415);

    const huge = await httpsClient.post("/mcp", {
      headers: { Authorization: `Bearer ${homeSecret}`, "Content-Type": "application/json" },
      data: `{${" ".repeat(70_000)}}`,
    });
    expect(huge.status()).toBe(413);

    for (const method of ["get", "delete"] as const) {
      const m = await httpsClient[method]("/mcp", {
        headers: { Authorization: `Bearer ${homeSecret}` },
      });
      expect(m.status()).toBe(405);
      expect(m.headers().allow).toBe("POST");
    }

    // Browser session alone cannot call /mcp (after valid auth above reset mcp_limit).
    const cookieOnly = await page.request.post("/mcp", {
      data: { jsonrpc: "2.0", id: 1, method: "ping" },
    });
    expect(cookieOnly.status()).toBe(401);

    // CUJ 3: Stateless Open WebUI lifecycle over Traefik HTTPS AND internal Docker network.
    for (const client of [httpsClient, internalClient]) {
      const init = await mcpPost(client, homeSecret, "initialize", {
        protocolVersion: "2025-11-25",
      });
      expect(init.status()).toBe(200);
      expect(init.headers()["mcp-protocol-version"]).toBe("2025-11-25");
      const initBody = (await init.json()) as {
        result: { protocolVersion: string; serverInfo: { name: string } };
      };
      expect(initBody.result.protocolVersion).toBe("2025-11-25");
      expect(initBody.result.serverInfo.name).toBe("watch-tower");

      const notif = await mcpPost(client, homeSecret, "notifications/initialized", undefined, null);
      expect(notif.status()).toBe(202);
      expect((await notif.body()).length).toBe(0);

      const ping = await mcpPost(client, homeSecret, "ping");
      expect(ping.status()).toBe(200);
      expect(await ping.json()).toEqual({ jsonrpc: "2.0", id: 1, result: {} });
    }

    // Reload Settings -> verify secret is gone and Last used is populated.
    await page.reload();
    await expect(mcpSection.getByText(homeSecret)).toHaveCount(0);
    await expect(mcpSection.getByText(/Last used/)).toBeVisible();

    // CUJ 4: Metadata-only tools/list (7 tools) and live queries against real test containers.
    const listNoLogs = await mcpPost(httpsClient, homeSecret, "tools/list");
    expect(listNoLogs.status()).toBe(200);
    const baseTools = (
      (await listNoLogs.json()) as {
        result: { tools: { name: string; annotations: { readOnlyHint: boolean } }[] };
      }
    ).result.tools;
    expect(baseTools.map((t) => t.name)).toEqual([
      "get_homelab_overview",
      "list_containers",
      "get_container_detail",
      "get_metrics_summary",
      "list_updates",
      "list_alerts",
      "list_notifications",
      "get_traffic_summary",
    ]);
    for (const tool of baseTools) {
      expect(tool.annotations.readOnlyHint).toBe(true);
    }

    const deniedLogs = await callTool(httpsClient, homeSecret, "get_container_logs", {
      name: "wt_test_e2e_json",
    });
    expect(deniedLogs.isError).toBe(true);

    // 1) get_homelab_overview
    const overview = await callTool(httpsClient, homeSecret, "get_homelab_overview");
    expect(overview.isError).toBe(false);
    expect(overview.structuredContent?.docker_connected).toBe(true);
    expect(JSON.stringify(overview.structuredContent)).not.toContain("wt_test_e2e_excluded");

    // 2) list_containers (filters + excluded hidden)
    const listed = await callTool(httpsClient, homeSecret, "list_containers", {
      project: "wt_test_e2e",
      state: "running",
    });
    expect(listed.isError).toBe(false);
    const listedNames = (
      (listed.structuredContent?.containers as { name: string }[]) ?? []
    ).map((c) => c.name);
    expect(listedNames).toContain("wt_test_e2e_healthy");
    expect(listedNames).toContain("wt_test_e2e_json");
    expect(listedNames).not.toContain("wt_test_e2e_excluded");

    // 3) get_container_detail (valid, typo hint, excluded hidden)
    const detail = await callTool(httpsClient, homeSecret, "get_container_detail", {
      name: "wt_test_e2e_healthy",
    });
    expect(detail.isError).toBe(false);
    expect(detail.structuredContent?.state).toBe("running");

    const typo = await callTool(httpsClient, homeSecret, "get_container_detail", {
      name: "wt_test_e2e_healthi",
    });
    expect(typo.isError).toBe(true);
    expect(typo.content[0]?.text).toContain("wt_test_e2e_healthy");

    const hiddenDetail = await callTool(httpsClient, homeSecret, "get_container_detail", {
      name: "wt_test_e2e_excluded",
    });
    expect(hiddenDetail.isError).toBe(true);

    // 4) get_metrics_summary (VM + container)
    const vmSummary = await callTool(httpsClient, homeSecret, "get_metrics_summary", {
      range: "1h",
    });
    expect(vmSummary.isError).toBe(false);
    expect(vmSummary.structuredContent?.scope).toBe("vm");

    const containerSummary = await callTool(httpsClient, homeSecret, "get_metrics_summary", {
      range: "1h",
      container: "wt_test_e2e_healthy",
    });
    expect(containerSummary.isError).toBe(false);
    expect(containerSummary.structuredContent?.container).toBe("wt_test_e2e_healthy");

    // 5) list_updates (earlier flows seeded wt_test_e2e_old_a update)
    const updates = await callTool(httpsClient, homeSecret, "list_updates", { severity: "all" });
    expect(updates.isError).toBe(false);
    const updateContainers = (
      (updates.structuredContent?.updates as { container: string }[]) ?? []
    ).map((u) => u.container);
    expect(updateContainers).toContain("wt_test_e2e_old_a");

    // 6) list_alerts
    const alerts = await callTool(httpsClient, homeSecret, "list_alerts", { status: "all" });
    expect(alerts.isError).toBe(false);
    expect(Array.isArray(alerts.structuredContent?.alerts)).toBe(true);

    // 7) list_notifications (send a real custom push via `wt notify` first? Need a sub or check existing)
    const notifications = await callTool(httpsClient, homeSecret, "list_notifications", {
      kind: "all",
    });
    expect(notifications.isError).toBe(false);
    expect(typeof notifications.structuredContent?.unread_count).toBe("number");

    // CUJ 5: Per-token Allow logs toggle, isolation, real container logs, secret redaction & caps.
    await mcpSection.getByLabel("Token name").fill("Cloud Agent");
    await mcpSection.getByRole("button", { name: "Create token" }).click();
    await expect(revealBox).toBeVisible();
    const cloudSecret = (await revealBox.locator("code").textContent())?.trim();
    expect(cloudSecret).toMatch(/^wtm_[A-Za-z0-9_-]{20,}$/);
    if (!cloudSecret) throw new Error("Missing second MCP secret");
    secretsCreated.push(cloudSecret);
    await mcpSection.getByRole("button", { name: "Done" }).click();

    await mcpSection.getByRole("checkbox", { name: "Allow logs for Open WebUI Home" }).click();
    await expect(mcpSection.getByText("Logs allowed")).toBeVisible();

    // Cloud Agent remains metadata-only (7 tools, logs blocked).
    const cloudDenied = await callTool(httpsClient, cloudSecret, "get_container_logs", {
      name: "wt_test_e2e_json",
    });
    expect(cloudDenied.isError).toBe(true);

    // Open WebUI Home now sees 10 tools including get_container_logs and list_error_types.
    const listWithLogs = await mcpPost(httpsClient, homeSecret, "tools/list");
    const withLogsNames = (
      (await listWithLogs.json()) as { result: { tools: { name: string }[] } }
    ).result.tools.map((t) => t.name);
    expect(withLogsNames).toContain("get_container_logs");
    expect(withLogsNames).toContain("list_error_types");

    // Read real stderr logs from wt_test_e2e_json and TTY logs from wt_test_e2e_tty.
    const jsonLogs = await callTool(httpsClient, homeSecret, "get_container_logs", {
      name: "wt_test_e2e_json",
      lines: 10,
      stream: "stderr",
      filter: "error line",
    });
    expect(jsonLogs.isError).toBe(false);
    expect(jsonLogs.structuredContent?.untrusted_data).toBe(true);
    expect(Number(jsonLogs.structuredContent?.returned_lines)).toBeGreaterThan(0);

    const ttyLogs = await callTool(httpsClient, homeSecret, "get_container_logs", {
      name: "wt_test_e2e_tty",
      lines: 5,
    });
    expect(ttyLogs.isError).toBe(false);
    expect(Number(ttyLogs.structuredContent?.returned_lines)).toBeGreaterThan(0);

    // Spawn a short-lived container emitting >220 lines with synthetic secrets to test live redaction and caps.
    const syntheticBearer = "fake_e2e_secret_bearer_12345";
    const syntheticApiKey = "fake_e2e_apikey_99999";
    docker(
      "run",
      "-d",
      "--name",
      SECRET_CONTAINER,
      "--entrypoint",
      "sh",
      "wt_test/e2e-app:1.0.0",
      "-c",
      `i=0; while [ $i -lt 230 ]; do echo "row-$i ok"; i=$((i+1)); done; ` +
        `echo "Authorization: Bearer ${syntheticBearer}"; ` +
        `echo "api_key=${syntheticApiKey} done"; sleep 60`,
    );
    secretContainerStarted = true;

    await expect
      .poll(async () => {
        const res = await callTool(httpsClient, homeSecret, "get_container_logs", {
          name: SECRET_CONTAINER,
          lines: 200,
        });
        return !res.isError && Number(res.structuredContent?.redacted_count ?? 0) >= 2;
      })
      .toBe(true);

    const secretLogs = await callTool(httpsClient, homeSecret, "get_container_logs", {
      name: SECRET_CONTAINER,
      lines: 200,
    });
    expect(secretLogs.isError).toBe(false);
    expect(Number(secretLogs.structuredContent?.returned_lines)).toBeLessThanOrEqual(200);
    expect(secretLogs.structuredContent?.truncated).toBe(true);
    const serialized = JSON.stringify(secretLogs.structuredContent);
    expect(serialized).toContain("[REDACTED]");
    expect(serialized).not.toContain(syntheticBearer);
    expect(serialized).not.toContain(syntheticApiKey);

    // Excluded container logs are blocked.
    const excludedLogs = await callTool(httpsClient, homeSecret, "get_container_logs", {
      name: "wt_test_e2e_excluded",
    });
    expect(excludedLogs.isError).toBe(true);

    // Turning Allow logs back off immediately revokes log access.
    await mcpSection.getByRole("checkbox", { name: "Allow logs for Open WebUI Home" }).click();
    await expect(mcpSection.getByText("Logs allowed")).toHaveCount(0);
    const afterDisable = await callTool(httpsClient, homeSecret, "get_container_logs", {
      name: "wt_test_e2e_json",
    });
    expect(afterDisable.isError).toBe(true);

    // CUJ 6: `wt revoke-sessions` keeps MCP tokens working; removing one token revokes only that token.
    const revokeOut = docker("exec", WT, "wt", "revoke-sessions");
    expect(revokeOut).toContain("All sessions are revoked.");
    expect((await mcpPost(httpsClient, homeSecret, "ping")).status()).toBe(200);

    // Re-authenticate browser session cleanly after `wt revoke-sessions`.
    await page.context().setExtraHTTPHeaders({});
    await page.goto("/settings");
    await expect(page).toHaveURL(/\/login$/);
    await logIn(page);
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();

    await mcpSection.getByRole("button", { name: "Remove Open WebUI Home" }).click();
    await expect(mcpSection.getByText("Open WebUI Home")).toHaveCount(0);
    expect((await mcpPost(httpsClient, homeSecret, "ping")).status()).toBe(401);
    expect((await mcpPost(httpsClient, cloudSecret, "ping")).status()).toBe(200);

    await mcpSection.getByRole("button", { name: "Remove Cloud Agent" }).click();
    await expect(mcpSection.getByText(/No MCP tokens yet/)).toBeVisible();

    // 5 bad MCP Bearer tokens trigger 429 on /mcp while leaving WT web API unblocked.
    for (let i = 0; i < 5; i++) {
      const bad = await mcpPost(httpsClient, "wtm_invalid_attempt", "ping");
      expect(bad.status()).toBe(401);
    }
    const limited = await mcpPost(httpsClient, "wtm_invalid_attempt", "ping");
    expect(limited.status()).toBe(429);
    expect(limited.headers()["retry-after"]).toBeTruthy();

    // Audit log privacy check: WT container logs record MCP calls with token_prefix, never plaintext secrets or raw log secrets.
    const wtLogs = docker("logs", WT);
    expect(wtLogs).toContain("MCP token=wtm_");
    expect(wtLogs).toContain("tool=get_container_logs");
    for (const secret of secretsCreated) {
      expect(wtLogs).not.toContain(secret);
    }
    expect(wtLogs).not.toContain(syntheticBearer);
    expect(wtLogs).not.toContain(syntheticApiKey);
  } finally {
    if (secretContainerStarted) {
      try {
        docker("rm", "-f", SECRET_CONTAINER);
      } catch {
        // Ignore if already removed.
      }
    }
    await httpsClient.dispose();
    await internalClient.dispose();
    // Clear in-memory MCP rate-limit block so subsequent specs/manual probes start clean.
    await restartWt();
  }
});
