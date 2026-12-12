// E2E tests against the stack of compose.test.yaml (run them with run.sh).
//  - flows: the flows (specs/flows) on Chromium at desktop size, one at a time, in order.
//    They change the WT state.
//  - <browser>-<size>: read-only checks (specs/checks: smoke, accessibility, visual) on
//    Chromium at desktop, iPhone and Pixel sizes, and WebKit at desktop and Pixel sizes (the
//    admin does not use an iPhone). They run after flows.
import { defineConfig, devices } from "@playwright/test";

import { BASE_URL } from "./helpers/stack";

const SIZES = {
  desktop: devices["Desktop Chrome"],
  iphone: devices["iPhone 15"],
  // The main phone of the admin.
  pixel: devices["Pixel 10 Pro"],
};
const BROWSERS = ["chromium", "webkit"] as const;

export default defineConfig({
  testDir: "specs",
  fullyParallel: false,
  workers: 1,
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
      name: "flows",
      testMatch: ["flows/**/*.spec.ts"],
      // A login can wait up to 30 s for a new TOTP step. WT restarts and checks take time too.
      timeout: 120_000,
      use: { ...devices["Desktop Chrome"] },
    },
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
    ...BROWSERS.flatMap((browserName) =>
      Object.entries(SIZES)
        // No WebKit at iPhone size: the admin does not use an iPhone.
        .filter(([size]) => !(browserName === "webkit" && size === "iphone"))
        .map(([size, device]) => ({
          name: `${browserName}-${size}`,
          testMatch: ["checks/**/*.spec.ts"],
          dependencies: ["flows"],
          use: { ...device, browserName },
        })),
    ),
  ],
});
