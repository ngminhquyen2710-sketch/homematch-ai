import { test, expect } from '@playwright/test';

// Read-only checks against an actual deployment. No route interception or fixtures.
const origin = process.env.GATE2_LIVE_ORIGIN;
test.skip(!origin, 'Set GATE2_LIVE_ORIGIN to a real running deployment');

test('published catalog is served by the API and displayed in the browser', async ({ page, request }) => {
  const response = await request.get(`${origin}/api/hm/catalog/properties?limit=100`);
  expect(response.ok()).toBeTruthy();
  const payload = await response.json();
  const items = Array.isArray(payload) ? payload : (payload.items ?? payload.properties ?? []);
  expect(items.length).toBeGreaterThan(0);
  await page.goto(`${origin}/homes`);
  await expect(page.locator('a[href^="/homes/"]').first()).toBeVisible();
});

test('a missing property has a recoverable error screen', async ({ page }) => {
  await page.goto(`${origin}/homes/audit-nonexistent-property`);
  await expect(page.getByRole('heading', { name: 'Không tìm thấy căn hộ' })).toBeVisible();
  await expect(page.getByRole('link', { name: /Quay lại danh sách/ })).toBeVisible();
});
