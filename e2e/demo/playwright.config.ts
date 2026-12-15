// The README screenshots against the demo stack (demo/compose.yaml). Run them with demo/run.sh.
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  testMatch: ["screenshots.spec.ts"],
  workers: 1,
  forbidOnly: true,
  // Setup, Check now, and a login that waits for a new TOTP step.
  timeout: 300_000,
  reporter: [["list"]],
  use: {
    baseURL: "https://wt.test",
    // Traefik in the stack has a self-signed certificate.
    ignoreHTTPSErrors: true,
    colorScheme: "dark",
    actionTimeout: 30_000,
    trace: "retain-on-failure",
  },
});
