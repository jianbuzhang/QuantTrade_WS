// Playwright configuration for QT Console end-to-end and performance tests.
const { defineConfig } = require("@playwright/test");

const PORT = process.env.QT_E2E_PORT || "8130";
const BASE_URL = process.env.QT_E2E_BASE || `http://127.0.0.1:${PORT}`;

module.exports = defineConfig({
  testDir: "./tests/e2e",
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [
    ["list"],
    ["html", { open: "never", outputFolder: "playwright-report" }]
  ],
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
    locale: "zh-CN",
    timezoneId: "UTC"
  },
  webServer: {
    command: "python scripts/run_e2e_server.py",
    url: `${BASE_URL}/api/v1/health`,
    reuseExistingServer: false,
    timeout: 30_000,
    stdout: "pipe",
    stderr: "pipe"
  }
});
