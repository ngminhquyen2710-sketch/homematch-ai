import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e', testMatch: 'ai-flow-evidence.spec.js',
  workers: 1, retries: 0, timeout: 180000,
  outputDir: '../data/ai-flow-playwright', reporter: 'list',
  use: { browserName: 'chromium', headless: true, trace: 'off', video: 'off', screenshot: 'off' },
});
