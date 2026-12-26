import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir:"./e2e",testMatch:"staff-dashboard.spec.js",workers:1,retries:0,timeout:30000,
  outputDir:"../data/staff-playwright",reporter:[["list"]],
  use:{baseURL:"http://127.0.0.1:3011",browserName:"chromium",trace:"off"},
  webServer:{command:"npm run dev -- --port 3011 --hostname 127.0.0.1",url:"http://127.0.0.1:3011",reuseExistingServer:false,timeout:120000},
});
