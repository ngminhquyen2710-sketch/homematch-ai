import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir: './e2e',
  testMatch: 'platform-ai-audit.spec.js',
  workers: 1,
  retries: 0,
  timeout: 45000,
  outputDir: '../data/platform-console-browser',
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:3027',
    browserName: 'chromium',
    trace: 'retain-on-failure'
  },
  webServer: {
    command: 'npm run dev -- --port 3027 --hostname 127.0.0.1',
    env: {
      HM_NEXT_DIST_DIR: '.next-platform-console'
    },
    url: 'http://127.0.0.1:3027',
    reuseExistingServer: false,
    timeout: 120000
  }
});
