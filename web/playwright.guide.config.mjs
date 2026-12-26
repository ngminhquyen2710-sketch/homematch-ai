import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e', testMatch: ['first-login-guide.spec.js'], workers: 1, retries: 0,
  timeout: 30000, outputDir: '../data/guide-playwright', reporter: [['list']],
  use: { baseURL: 'http://127.0.0.1:3012', browserName: 'chromium', trace: 'retain-on-failure' },
  webServer: { command: 'node scripts/media-test-server.mjs', url: 'http://127.0.0.1:3012', reuseExistingServer: false, timeout: 120000 },
});
