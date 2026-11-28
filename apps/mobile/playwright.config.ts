import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    baseURL: "http://127.0.0.1:4174",
    permissions: ["geolocation"],
    geolocation: { latitude: 42.6977, longitude: 23.3219, accuracy: 10 },
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: "node scripts/serve-web.mjs",
    port: 4174,
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
});
