import { defineConfig } from '@playwright/test';
process.env.HM_NEXT_DIST_DIR='.next-workflow';
export default defineConfig({
  testDir:'./e2e',testMatch:['comprehensive-audit.spec.js','consultation-workflow.spec.js','consultation-result.spec.js','consultation-recheck.spec.js','staff-chat-layout.spec.js','staff-chat-improvements.spec.js'],
  workers:1,retries:0,timeout:30000,outputDir:'../data/workflow-browser',reporter:[['list']],
  use:{baseURL:'http://127.0.0.1:3028',browserName:'chromium',trace:'retain-on-failure'},
  webServer:{command:'node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 3028',url:'http://127.0.0.1:3028',reuseExistingServer:false,timeout:60000},
});
