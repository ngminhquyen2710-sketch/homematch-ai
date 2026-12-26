import { defineConfig } from '@playwright/test';
process.env.HM_NEXT_DIST_DIR = '.next-sales-chat';
export default defineConfig({
  testDir:'./e2e', testMatch:['staff-chat-layout.spec.js','staff-chat-improvements.spec.js','sales-legacy-ai.spec.js'],
  workers:1, retries:0, timeout:30000, outputDir:'../data/sales-chat-browser', reporter:[['list']],
  use:{baseURL:'http://127.0.0.1:3024', browserName:'chromium', trace:'off'},
  webServer:{command:'node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 3024', url:'http://127.0.0.1:3024', reuseExistingServer:false, timeout:60000},
});
