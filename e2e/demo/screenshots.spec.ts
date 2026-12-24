// The README screenshots: desktop and Pixel phone, dark mode. demo/run.sh starts the demo
// stack (only demo containers and demo history), runs this spec and copies out/ to
// docs/screenshots/.
import { execFileSync } from "node:child_process";

import { type Browser, devices, expect, type Page, test } from "@playwright/test";

import { totp } from "../helpers/totp";

const WT = "wt_test_demo_wt";
const PASSWORD = "demo-password-1234";
const OUT = "demo/out";
// Time for the charts to draw after the data comes.
const DRAW_MS = 2500;

const step = () => Math.floor(Date.now() / 30_000);

/** The setup token in the WT log. */
function setupToken(): string {
  const log = execFileSync("docker", ["logs", WT], { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
  const token = [...log.matchAll(/use this setup token: (\S+)/g)].at(-1)?.[1];
  if (!token) throw new Error("No setup token in the WT log");
  return token;
}


type Device = (typeof devices)[string];
const DESKTOP: Device = { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 };
const PHONE: Device = { ...devices["Pixel 10 Pro"], deviceScaleFactor: 2 };

interface Admin {
  secret: string;
  // The last TOTP step that WT saw. WT rejects a used step.
  used: number;
}

/** The first setup. Returns the tab token. */
async function setUp(page: Page, admin: Admin): Promise<string> {
  await page.goto("/setup");
  await page.getByLabel("Setup token").fill(setupToken());
  await page.getByRole("button", { name: "Next" }).click();
  admin.secret = (await page.getByText(/^Secret:/).locator("code").textContent()) ?? "";
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Password again").fill(PASSWORD);
  admin.used = step();
  await page.getByLabel("TOTP code").fill(totp(admin.secret, admin.used));
  return tabToken(page, "/api/auth/setup/finish", page.getByRole("button", { name: "Set up" }).click());
}

/** Log in with a TOTP step that WT did not see yet. Returns the tab token. */
async function logIn(page: Page, admin: Admin): Promise<string> {
  while (step() <= admin.used) await page.waitForTimeout(500);
  admin.used = step();
  await page.goto("/login");
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("TOTP code").fill(totp(admin.secret, admin.used));
  return tabToken(page, "/api/auth/login", page.getByRole("button", { name: "Log in" }).click());
}

async function tabToken(page: Page, url: string, click: Promise<void>): Promise<string> {
  const [response] = await Promise.all([
    page.waitForResponse((res) => res.url().endsWith(url) && res.status() === 200),
    click,
  ]);
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  return ((await response.json()) as { tab_token: string }).tab_token;
}

/**
 * A logged-in page for the screenshots. The app keeps the tab token only in memory and logs
 * out on pagehide (the session lock), so a page load would end the session. Thus log in on a
 * page that does not load again, then use its cookie and token in a new context (as the E2E
 * specs do). The new page has no token in memory, so its page loads send no logout.
 */
async function loggedInPage(browser: Browser, device: Device, login: (page: Page) => Promise<string>): Promise<Page> {
  const options = { ...device, colorScheme: "dark" as const };
  const loginContext = await browser.newContext(options);
  const token = await login(await loginContext.newPage());
  const storageState = await loginContext.storageState();
  await loginContext.close();
  const context = await browser.newContext({
    ...options,
    storageState,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
  });
  return context.newPage();
}

async function open(page: Page, path: string, heading: string): Promise<void> {
  await page.goto(path);
  await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  await page.waitForTimeout(DRAW_MS);
}

async function shoot(page: Page, path: string, heading: string, name: string): Promise<void> {
  await open(page, path, heading);
  await page.screenshot({ path: `${OUT}/${name}.png` });
}

/** Show 24 hours in all charts (the app keeps the range for all charts). */
async function showDay(page: Page): Promise<void> {
  await open(page, "/", "Overview");
  await page.getByLabel("Range").first().selectOption("24h");
}

test("README screenshots", async ({ browser }) => {
  const admin: Admin = { secret: "", used: 0 };
  const desktop = await loggedInPage(browser, DESKTOP, (page) => setUp(page, admin));

  // Check now: WT finds the updates on the fake GitHub.
  await desktop.goto("/apps");
  const checkNow = desktop.getByRole("button", { name: "Check now", exact: true });
  await checkNow.click();
  await expect(checkNow).toBeEnabled({ timeout: 60_000 });
  await expect(desktop.getByText(/^Last check: /)).toBeVisible();

  // The browser draws the pages in the same VM: wait until the live CPU is quiet again and
  // the sampler has the container values.
  await desktop.waitForTimeout(30_000);
  await showDay(desktop);
  await shoot(desktop, "/", "Overview", "overview");
  await shoot(desktop, "/apps?group=photos", "Apps", "apps");
  // The update of the container: the release notes and the severity.
  await open(desktop, "/containers/photos-server", "photos-server");
  await desktop.getByRole("heading", { name: "Release source" }).evaluate((el) => el.scrollIntoView({ block: "center" }));
  await desktop.waitForTimeout(500);
  await desktop.screenshot({ path: `${OUT}/container.png` });
  await desktop.goto("/containers/photos-ml/logs");
  await expect(desktop.getByText(/face-detect/).first()).toBeVisible({ timeout: 30_000 });
  await desktop.waitForTimeout(DRAW_MS);
  await desktop.screenshot({ path: `${OUT}/logs.png` });
  // The traffic of an app for 7 days: the red marker is the update that made it slower.
  await open(desktop, "/containers/media-server", "media-server");
  await desktop.getByLabel("Range").first().selectOption("7d");
  await desktop.getByRole("heading", { name: "Traffic", exact: true }).evaluate((el) => el.scrollIntoView({ block: "start" }));
  await desktop.waitForTimeout(DRAW_MS);
  await desktop.screenshot({ path: `${OUT}/traffic.png` });

  // Each tab has its own session: the phone logs in too.
  const phone = await loggedInPage(browser, PHONE, (page) => logIn(page, admin));
  await showDay(phone);
  await shoot(phone, "/", "Overview", "phone-overview");
  await shoot(phone, "/containers/photos-server", "photos-server", "phone-container");
});
