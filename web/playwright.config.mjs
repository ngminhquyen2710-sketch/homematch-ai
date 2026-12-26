import { defineConfig } from "@playwright/test";
import { browserLanes } from "./e2e-lanes.mjs";
const port = Number(process.env.HM_E2E_PORT || 3000);
export default defineConfig({
  testDir: "./e2e",
  testMatch: browserLanes.core,
  workers: 1,
  retries: 0,
  timeout: 60000,
  outputDir: "../data/hm-playwright",
  reporter: [["list"]],
  webServer: process.env.HM_E2E_START_SERVER === "1" ? {
    command: `node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port ${port}`,
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: false,
    timeout: 120000
  } : undefined,
  use: { baseURL: process.env.HM_E2E_BASE_URL || `http://127.0.0.1:${port}`, browserName: "chromium", trace: "off" }
});
