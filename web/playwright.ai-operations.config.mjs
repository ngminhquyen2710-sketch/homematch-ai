import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./e2e", testMatch: "ai-operations.spec.js", workers: 1, retries: 0, timeout: 30000,
  outputDir: "../data/ai-operations-playwright", reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:3013", browserName: "chromium", trace: "off" },
  webServer: { command: "npm run dev -- --port 3013 --hostname 127.0.0.1", url: "http://127.0.0.1:3013", reuseExistingServer: false, timeout: 120000 },
});
