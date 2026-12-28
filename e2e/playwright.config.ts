// E2E tests against the stack of compose.test.yaml (run them with run.sh).
//  - flows, flows-waits, flows-restarts: the flows (specs/flows) on Chromium at desktop size.
//    They change the WT state, so they run one at a time, in order. Only flows-waits runs its
//    files at the same time: they wait for WT for minutes and do not change the same things.
//  - <browser>-<size>: read-only checks (specs/checks: smoke, accessibility, PWA) on
//    Chromium at desktop, iPhone and Pixel sizes, and WebKit at desktop and Pixel sizes (the
//    admin does not use an iPhone). They run after the flows, in parallel.
//  - visual-<browser>-<size>: the screenshots (specs/checks/visual.spec.ts), in parallel. They
//    run after the other checks, because they need the alerts off.
import { defineConfig, devices } from "@playwright/test";

import { BASE_URL } from "./helpers/stack";

const SIZES = {
  desktop: devices["Desktop Chrome"],
  iphone: devices["iPhone 15"],
  // The main phone of the admin.
  pixel: devices["Pixel 10 Pro"],
};
const BROWSERS = ["chromium", "webkit"] as const;

// Flows that wait for a WT timeout or a restart window, and the logs flow (it only reads).
const WAIT_FLOWS = /flows\/(07-llm-timeout|08-health|09-logs)\.spec\.ts$/;
// WT restarts, its data goes away or all sessions end: nothing else can run at the same time.
const RESTART_FLOWS = /flows\/1\d-.*\.spec\.ts$/;

const VISUAL = /checks\/visual\.spec\.ts$/;

/** Each browser at each size. */
const SIZED = BROWSERS.flatMap((browserName) =>
  Object.entries(SIZES)
    // No WebKit at iPhone size: the admin does not use an iPhone.
    .filter(([size]) => !(browserName === "webkit" && size === "iphone"))
    .map(([size, device]) => ({ name: `${browserName}-${size}`, use: { ...device, browserName } })),
);

const FLOW = {
  // WT restarts and update checks take time.
  timeout: 120_000,
  use: { ...devices["Desktop Chrome"] },
};

export default defineConfig({
  testDir: "specs",
  fullyParallel: false,
  // The checks. WT has 1 CPU, so more workers do not help.
  workers: 6,
  forbidOnly: true,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: BASE_URL,
    // Traefik in the stack has a self-signed certificate.
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
  },
  projects: [
    {
      ...FLOW,
      name: "flows",
      testMatch: ["flows/**/*.spec.ts"],
      testIgnore: [WAIT_FLOWS, RESTART_FLOWS],
      workers: 1,
    },
    { ...FLOW, name: "flows-waits", testMatch: WAIT_FLOWS, dependencies: ["flows"], workers: 3 },
    { ...FLOW, name: "flows-restarts", testMatch: RESTART_FLOWS, dependencies: ["flows-waits"], workers: 1 },
    { name: "checks-setup", testMatch: ["setup/checks.setup.ts"], dependencies: ["flows-restarts"] },
    { name: "visual-setup", testMatch: ["setup/visual.setup.ts"], dependencies: SIZED.map(({ name }) => name) },
    // Only with FOOTPRINT=1 run.sh: it needs the footprint containers. No flows first:
    // the 50 more containers would change the flow 3 list.
    ...(process.env.FOOTPRINT
      ? [
          {
            name: "footprint",
            testMatch: ["footprint/**/*.spec.ts"],
            timeout: 180_000,
            use: { ...devices["Desktop Chrome"] },
          },
        ]
      : []),
    ...SIZED.map((project) => ({
      ...project,
      testMatch: ["checks/**/*.spec.ts"],
      testIgnore: VISUAL,
      dependencies: ["checks-setup"],
      fullyParallel: true,
    })),
    ...SIZED.map((project) => ({
      ...project,
      name: `visual-${project.name}`,
      testMatch: VISUAL,
      dependencies: ["visual-setup"],
      fullyParallel: true,
      snapshotPathTemplate: `{snapshotDir}/{testFileDir}/{testFileName}-snapshots/{arg}-${project.name}{-snapshotSuffix}{ext}`,
    })),
  ],
});
