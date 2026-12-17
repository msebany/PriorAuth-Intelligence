import { defineConfig, devices } from "@playwright/test"

// End-to-end tests (npm run test:e2e). Browsers: npx playwright install chromium.
// BASE_URL set (e.g. the live production URL for e2e/smoke.spec.ts): test that server and
// start none; otherwise `npm run start` on localhost:3000 as before.
const BASE_URL = process.env.BASE_URL?.trim().replace(/\/+$/, "")

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: "list",
  use: {
    baseURL: BASE_URL || "http://localhost:3000",
    trace: "on-first-retry",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: BASE_URL
    ? undefined
    : {
        command: "npm run start",
        url: "http://localhost:3000/login",
        reuseExistingServer: !process.env.CI,
      },
})
