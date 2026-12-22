import { defineConfig, devices } from "@playwright/test";

const reportDirectory = "artifacts/test-reports/browser-e2e";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  timeout: 20 * 60 * 1000,
  expect: { timeout: 15_000 },
  reporter: [
    ["list"],
    ["junit", { outputFile: process.env.BROWSER_E2E_JUNIT ?? `${reportDirectory}/junit.xml` }],
  ],
  outputDir: `${reportDirectory}/playwright-results`,
  use: {
    ...devices["Desktop Chrome"],
    actionTimeout: 30_000,
    baseURL: process.env.BROWSER_E2E_BASE_URL ?? "http://127.0.0.1:18080",
    navigationTimeout: 30_000,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    video: "retain-on-failure",
  },
});