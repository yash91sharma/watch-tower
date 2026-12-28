// Helpers for the E2E stack (compose.test.yaml). The runner has the Docker CLI and the host
// Docker socket, and it is on the e2e network (it reaches github:8000, llm:8000, push:8000).
import { execFileSync } from "node:child_process";

import type { APIRequestContext } from "@playwright/test";

export const BASE_URL = "https://wt.test";
export const WT = "wt_test_e2e_wt";
export const GITHUB_URL = "http://github:8000";
export const LLM_URL = "http://llm:8000";
export const PUSH_URL = "http://push:8000";
export const PUSH_TOKEN = "e2e-push-token";

async function controlFetch(label: string, url: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(url, init);
  if (!response.ok) throw new Error(`${label}: ${String(response.status)}`);
  return response;
}

export function docker(...args: string[]): string {
  return execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** The newest setup token in the WT log. */
export function setupToken(): string {
  // WT logs to stdout.
  const tokens = [...docker("logs", WT).matchAll(/use this setup token: (\S+)/g)].map((match) => match[1]);
  const token = tokens.at(-1);
  if (!token) throw new Error("No setup token in the WT log");
  return token;
}

/** Restart WT and wait until it is healthy. */
export async function restartWt(): Promise<void> {
  docker("restart", WT);
  await waitHealthy();
}

async function waitHealthy(): Promise<void> {
  for (let tries = 0; tries < 60; tries++) {
    if (docker("inspect", "-f", "{{.State.Health.Status}}", WT).trim() === "healthy") return;
    await sleep(1000);
  }
  throw new Error("WT is not healthy after the restart");
}

/** Run Python statements in the WT container, with `c` = a connection to the WT DB. */
function changeDb(...statements: string[]): void {
  const code = ["import datetime as d, sqlite3", "c = sqlite3.connect('/data/wt.db')", ...statements, "c.commit()"];
  docker("exec", WT, "python", "-c", code.join("; "));
}

/** Make all sessions old: last use `days` ago, and expired. */
export function ageSessions(days: number): void {
  changeDb(
    `t = (d.datetime.now(d.UTC) - d.timedelta(days=${String(days)})).strftime('%Y-%m-%d %H:%M:%S.%f')`,
    "c.execute('UPDATE session SET last_seen = ?, expires = ?', (t, t))",
  );
}

/** Make WT forget the last used TOTP step, so that a login can use the same code again. */
export function forgetTotpStep(): void {
  changeDb("c.execute('UPDATE admin SET last_totp_step = 0')");
}

/** Fake GitHub: add a release as the newest one. */
export async function addRelease(repo: string, tag: string, body = ""): Promise<void> {
  await controlFetch("Fake GitHub", `${GITHUB_URL}/_control/repos/${repo}/releases`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tag_name: tag, body }),
  });
}

/** Fake LLM: set the mode (good, slow or error). */
export async function setLlmMode(mode: "good" | "slow" | "error"): Promise<void> {
  await controlFetch("Fake LLM", `${LLM_URL}/_control/mode`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  });
}

/** Fake LLM: make the next `count` chat requests return HTTP 500. */
export async function setLlmFailNext(count: number): Promise<void> {
  await controlFetch("Fake LLM fail-next", `${LLM_URL}/_control/fail-next`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ count }),
  });
}

export interface PushChannel {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

export interface PushMessage {
  title: string;
  body: string;
  path: string;
  urgency: string;
  vapid_public_key: string;
}

/** Fake Web Push: create a subscriber keypair for `channel` on the push relay. */
export async function createPushChannel(channel: string): Promise<PushChannel> {
  const response = await controlFetch("Fake Push channel", `${PUSH_URL}/_control/subscriptions/${channel}`, {
    method: "POST",
  });
  return (await response.json()) as PushChannel;
}

/** Clear all WT push subscriptions, then subscribe one fake channel on WT. */
export async function usePushChannel(
  request: APIRequestContext,
  channel: string,
  label = "Pixel 10 Pro",
): Promise<PushChannel> {
  await clearPushSubscriptions(request);
  await resetPush();
  const sub = await createPushChannel(channel);
  const response = await request.post("/api/push/subscriptions", {
    data: { ...sub, label },
  });
  if (!response.ok()) throw new Error(`POST /api/push/subscriptions: ${String(response.status())}`);
  return sub;
}

/** Delete all WT push subscriptions through the API. */
export async function clearPushSubscriptions(request: APIRequestContext): Promise<void> {
  const response = await request.get("/api/push");
  if (!response.ok()) throw new Error(`GET /api/push: ${String(response.status())}`);
  const state = (await response.json()) as {
    subscriptions: { id: number }[];
  };
  for (const item of state.subscriptions) {
    await request.delete(`/api/push/subscriptions/${String(item.id)}`);
  }
}

/** Delete all WT passkeys through the API. */
export async function clearPasskeys(request: APIRequestContext): Promise<void> {
  const response = await request.get("/api/passkeys");
  if (!response.ok()) throw new Error(`GET /api/passkeys: ${String(response.status())}`);
  const state = (await response.json()) as {
    passkeys: { id: number }[];
  };
  for (const item of state.passkeys) {
    await request.delete(`/api/passkeys/${String(item.id)}`);
  }
}

/** Delete all WT MCP tokens through the API. */
export async function clearMcpTokens(request: APIRequestContext): Promise<void> {
  const response = await request.get("/api/mcp-tokens");
  if (!response.ok()) throw new Error(`GET /api/mcp-tokens: ${String(response.status())}`);
  const state = (await response.json()) as {
    tokens: { id: number }[];
  };
  for (const item of state.tokens) {
    await request.delete(`/api/mcp-tokens/${String(item.id)}`);
  }
}

/** Fake Web Push: all decrypted messages received on `channel`. */
export async function pushMessages(channel: string): Promise<PushMessage[]> {
  const response = await controlFetch("Fake Push messages", `${PUSH_URL}/_control/messages/${channel}`);
  return (await response.json()) as PushMessage[];
}

/** Fake Web Push: set relay mode (good, gone or error). */
export async function setPushMode(mode: "good" | "gone" | "error"): Promise<void> {
  await controlFetch("Fake Push mode", `${PUSH_URL}/_control/mode`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  });
}

/** Fake Web Push: reset mode to good and clear stored messages. */
export async function resetPush(): Promise<void> {
  await controlFetch("Fake Push reset", `${PUSH_URL}/_control/reset`, { method: "POST" });
}

/** Stop WT, delete its DB (wt.db and the WAL files) and start WT again: a new install. */
export async function deleteWtData(): Promise<void> {
  const image = docker("inspect", "-f", "{{.Config.Image}}", WT).trim();
  docker("stop", WT);
  docker("run", "--rm", "--entrypoint", "sh", "--volumes-from", WT, image, "-c", "rm -f /data/wt.db /data/wt.db-wal /data/wt.db-shm");
  docker("start", WT);
  await waitHealthy();
}
