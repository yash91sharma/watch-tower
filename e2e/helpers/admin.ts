// The admin of the E2E run. Flow 1 sets it up, the next flows log in with it. A state file
// keeps it, because a worker restarts after a failed test, and parallel workers share it.
import { existsSync, readFileSync, writeFileSync } from "node:fs";

import { type APIRequestContext, type Browser, type BrowserContext, expect, type Page, test } from "@playwright/test";

import {
  BASE_URL,
  clearMcpTokens,
  clearPasskeys,
  clearPushSubscriptions,
  forgetTotpStep,
  resetPush,
  setupToken,
} from "./stack";
import { totp } from "./totp";

const STATE_FILE = "/tmp/wt-e2e-state.json";
export const PASSWORD = "e2e-password-1234";

interface State {
  secret?: string;
  verifiedAt?: number;
}

function readState(): State {
  try {
    return JSON.parse(readFileSync(STATE_FILE, "utf8")) as State;
  } catch {
    return {};
  }
}

function writeState(changes: State): void {
  writeFileSync(STATE_FILE, JSON.stringify({ ...readState(), ...changes }));
}

export function saveSecret(secret: string): void {
  writeState({ secret });
}

export function savedSecret(): string {
  const { secret } = readState();
  if (!secret) throw new Error("No admin: run flow 1 (setup) first");
  return secret;
}

const currentStep = () => Math.floor(Date.now() / 30_000);

/**
 * The TOTP code of now. WT rejects a step that it already used (replay), and a new step can
 * take 30 s. So this makes WT forget the last used step. The backend tests check the replay.
 */
export function freshTotp(): string {
  forgetTotpStep();
  return totp(savedSecret(), currentStep());
}

/** The first setup on the setup page: token from the WT log, password, TOTP. Saves the secret and returns `tab_token`. */
export async function setUp(page: Page): Promise<string> {
  await page.goto("/setup");
  await page.getByLabel("Setup token").fill(setupToken());
  await page.getByRole("button", { name: "Next" }).click();

  const qr = page.getByRole("img", { name: "QR code for the authenticator app" });
  await expect(qr).toBeVisible();
  // A broken image is visible too. naturalWidth is 0 when the browser cannot render it.
  expect(await qr.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  const secret = (await page.getByText(/^Secret:/).locator("code").textContent()) ?? "";
  expect(secret).toMatch(/^[A-Z2-7]+$/);
  saveSecret(secret);

  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Password again").fill(PASSWORD);
  await page.getByLabel("TOTP code").fill(totp(secret, currentStep()));
  const [finishResponse] = await Promise.all([
    page.waitForResponse((res) => res.url().endsWith("/api/auth/setup/finish") && res.status() === 200),
    page.getByRole("button", { name: "Set up" }).click(),
  ]);
  const { tab_token: tabToken } = (await finishResponse.json()) as { tab_token: string };
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  return tabToken;
}

/** Log in on the login page with the admin password and a fresh TOTP code. */
export async function logIn(page: Page, password = PASSWORD): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("TOTP code").fill(freshTotp());
  await page.getByRole("button", { name: "Log in" }).click();
}

/** Log in, wait for the Overview (the home page), and return `tab_token`. */
export async function logInOk(page: Page): Promise<string> {
  await page.goto("/login");
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("TOTP code").fill(freshTotp());
  const [loginResponse] = await Promise.all([
    page.waitForResponse((res) => res.url().endsWith("/api/auth/login") && res.status() === 200),
    page.getByRole("button", { name: "Log in" }).click(),
  ]);
  const { tab_token: tabToken } = (await loginResponse.json()) as { tab_token: string };
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  return tabToken;
}

/** A saved login (browser cookie + per-tab Bearer token). useSession() puts both in each test. */
const SESSION_FILE = "/tmp/wt-e2e-session.json";
const TOKEN_FILE = "/tmp/wt-e2e-tab-token.txt";

type Cookies = Parameters<BrowserContext["addCookies"]>[0];

function readTabToken(): string {
  return readFileSync(TOKEN_FILE, "utf8").trim();
}

interface SessionOptions {
  /**
   * A login in the last 5 minutes: WT wants it for changes to passkeys and MCP tokens. Do not
   * use it in specs that run in parallel: the workers share the session and the TOTP code.
   */
  recentLogin?: boolean;
}

/** Call it in a spec file: each test of the file starts logged in. */
export function useSession(options: SessionOptions = {}): void {
  test.beforeEach(async ({ browser, context }) => {
    await saveSession(browser, options);
    const { cookies } = JSON.parse(readFileSync(SESSION_FILE, "utf8")) as { cookies: Cookies };
    await context.addCookies(cookies);
    await context.setExtraHTTPHeaders({ Authorization: `Bearer ${readTabToken()}` });
  });
}

/** Run `action` with a logged-in APIRequestContext (for beforeAll and afterAll hooks). */
export async function withSessionRequest(
  browser: Browser,
  action: (request: APIRequestContext) => Promise<void>,
  options: SessionOptions = {},
): Promise<void> {
  await saveSession(browser, options);
  const context = await browser.newContext({
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
    storageState: SESSION_FILE,
    extraHTTPHeaders: { Authorization: `Bearer ${readTabToken()}` },
  });
  try {
    await action(context.request);
  } finally {
    await context.close();
  }
}

/** Reset the fake push relay and remove all WT push subscriptions after a spec file. */
export function clearPushAfterAll(): void {
  test.afterAll(async ({ browser }) => {
    await resetPush();
    await withSessionRequest(browser, clearPushSubscriptions);
  });
}

/** Remove all WT passkeys after a spec file. */
export function clearPasskeysAfterAll(): void {
  test.afterAll(async ({ browser }) => {
    await withSessionRequest(browser, clearPasskeys, { recentLogin: true });
  });
}

/** Remove all WT MCP tokens after a spec file. */
export function clearMcpTokensAfterAll(): void {
  test.afterAll(async ({ browser }) => {
    await withSessionRequest(browser, clearMcpTokens, { recentLogin: true });
  });
}

/** Attach a Chromium CTAP2 virtual passkey authenticator to `page` for the duration of `run`. */
export async function withVirtualAuthenticator(
  context: BrowserContext,
  page: Page,
  run: () => Promise<void>,
): Promise<void> {
  const cdp = await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable", { enableUI: false });
  const { authenticatorId } = await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });
  try {
    await run();
  } finally {
    await cdp.send("WebAuthn.removeVirtualAuthenticator", { authenticatorId });
    await cdp.send("WebAuthn.disable");
    await cdp.detach();
  }
}

/**
 * Make SESSION_FILE + TOKEN_FILE hold a valid session and extend its 5-minute idle timer.
 * It logs in only if the saved session does not work any more.
 */
async function saveSession(browser: Browser, { recentLogin = false }: SessionOptions): Promise<void> {
  const options = { baseURL: BASE_URL, ignoreHTTPSErrors: true };
  if (existsSync(SESSION_FILE) && existsSync(TOKEN_FILE)) {
    const saved = await browser.newContext({
      ...options,
      storageState: SESSION_FILE,
      extraHTTPHeaders: { Authorization: `Bearer ${readTabToken()}` },
    });
    const keepalive = await saved.request.post("/api/auth/keepalive");
    if (keepalive.ok()) {
      const ageMs = Date.now() - (readState().verifiedAt ?? 0);
      if (recentLogin && ageMs >= 3.5 * 60_000) {
        const reauth = await saved.request.post("/api/auth/reauth/password", {
          data: { password: PASSWORD, totp_code: freshTotp() },
        });
        expect(reauth.ok()).toBe(true);
        writeState({ verifiedAt: Date.now() });
      }
      await saved.close();
      return;
    }
    await saved.close();
  }
  const context = await browser.newContext(options);
  const page = await context.newPage();
  // A new WT (for example the footprint run, with no flows first): set up the admin.
  const state = (await (await context.request.get("/api/auth/state")).json()) as { setup_required: boolean };
  const tabToken = state.setup_required ? await setUp(page) : await logInOk(page);
  writeState({ verifiedAt: Date.now() });
  await context.storageState({ path: SESSION_FILE });
  writeFileSync(TOKEN_FILE, tabToken);
  await context.close();
}
