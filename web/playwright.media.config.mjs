import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e", testMatch: ["media.spec.js", "staff-dashboard.spec.js"], workers: 1, retries: 0, timeout: 30000,
  outputDir: "../data/media-playwright", reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:3012", browserName: "chromium", trace: "retain-on-failure" },
  webServer: { command: "node scripts/media-test-server.mjs", url: "http://127.0.0.1:3012", reuseExistingServer: process.env.HM_MEDIA_TEST_EXTERNAL_SERVER === "1", timeout: 120000 },
});
