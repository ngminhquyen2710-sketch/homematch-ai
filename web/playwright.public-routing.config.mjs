import {defineConfig} from '@playwright/test';
export default defineConfig({
  testDir:'./e2e',testMatch:['public-agency-routing.spec.js','staff-chat-layout.spec.js','staff-chat-improvements.spec.js'],workers:1,timeout:45000,retries:0,
  outputDir:'../outputs/public-routing-browser',reporter:[['list']],
  use:{baseURL:'http://127.0.0.1:3027',browserName:'chromium'},
  webServer:{command:'npm run dev -- --hostname 127.0.0.1 --port 3027',url:'http://127.0.0.1:3027',env:{HM_NEXT_DIST_DIR:'.next-public-routing'},timeout:120000}
});
