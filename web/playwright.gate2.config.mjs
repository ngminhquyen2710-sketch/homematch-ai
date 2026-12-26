import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir: './e2e', testMatch: 'gate2-live.spec.js',
  workers: 1, timeout: 30000, reporter: 'list',
  use: { browserName: 'chromium', headless: true, screenshot: 'only-on-failure' },
});
