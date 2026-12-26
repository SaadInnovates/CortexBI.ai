import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against a running stack: web app, API, worker, Postgres, Redis and S3.
 * Locally, start them as in the README and run `pnpm e2e`; CI starts the built app itself.
 * Each run signs up a fresh account (e2e/auth.setup.ts), so runs never share data.
 */
const baseURL = process.env.E2E_BASE_URL ?? "http://localhost:3000";

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./e2e/.results",
  fullyParallel: false,
  workers: 1, // one account, one stack; the tests build on each other's data
  retries: process.env.CI ? 1 : 0,
  forbidOnly: Boolean(process.env.CI),
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? [["list"], ["html", { outputFolder: "e2e/.report", open: "never" }]] : "list",
  use: {
    baseURL,
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "journey",
      testMatch: /(journey|auth)\.spec\.ts/,
      dependencies: ["setup"],
      use: { storageState: "e2e/.auth/state.json" },
    },
    {
      name: "a11y",
      testMatch: /a11y\.spec\.ts/,
      dependencies: ["journey"], // scans pages that the journey filled with data
      use: { storageState: "e2e/.auth/state.json" },
    },
  ],
  webServer: process.env.CI
    ? { command: "pnpm start", url: baseURL, timeout: 120_000, reuseExistingServer: false }
    : undefined,
});
