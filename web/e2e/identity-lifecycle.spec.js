import { test, expect } from '@playwright/test';
const token = 'synthetic-token-for-local-ui-only';

test.beforeEach(async ({ page }) => {
  await page.route('**/api/hm/**', route => route.fulfill({
    status: route.request().url().endsWith('/auth/me') ? 401 : 200,
    json: route.request().url().endsWith('/auth/me') ? { detail: 'Sign in' } : { message: 'Queued' },
  }));
});

test('accept clears the fragment and supports keyboard submission', async ({ page }) => {
  await page.goto('/staff/accept#token=' + token);
  await expect(page.getByRole('heading', { name: 'Tham gia không gian làm việc' })).toBeVisible();
  await expect(page.getByLabel('Mã trong liên kết email')).toHaveValue(token);
  await expect(page).toHaveURL(/\/staff\/accept$/);
  await page.getByLabel('Mật khẩu tài khoản', { exact: true }).fill('synthetic-password-only');
  await page.getByRole('button', { name: 'Hiện mật khẩu' }).click();
  await expect(page.getByLabel('Mật khẩu tài khoản', { exact: true })).toHaveAttribute('type', 'text');
  await page.getByRole('button', { name: 'Xác nhận', exact: true }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('status')).toContainText('Đã xác minh lời mời');
  await expect(page.getByRole('status')).toBeFocused();
  await expect(page.getByLabel('Mã trong liên kết email')).toHaveCount(0);
});

test('mobile reset failure focuses the error and permits retry', async ({ page }) => {
  await page.route('**/api/hm/auth/reset', route => route.fulfill({ status: 400, json: { detail: 'Liên kết đã hết hạn.' } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/staff/reset#token=' + token);
  await page.getByLabel('Mật khẩu mới', { exact: true }).fill('synthetic-password-only');
  await page.getByRole('button', { name: 'Xác nhận', exact: true }).click();
  await expect(page.locator('#hm-page-content').getByRole('alert')).toContainText('Liên kết đã hết hạn');
  await expect(page.locator('#hm-page-content').getByRole('alert')).toBeFocused();
  await expect(page.getByRole('button', { name: 'Xác nhận', exact: true })).toBeEnabled();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('recovery works without an authenticated session', async ({ page }) => {
  await page.goto('/staff/recovery');
  await page.getByLabel('Email', { exact: true }).fill('unknown@synthetic.invalid');
  await page.getByRole('button', { name: 'Gửi hướng dẫn' }).click();
  await expect(page.getByRole('status')).toContainText('Nếu email đủ điều kiện');
  await expect(page.getByRole('link', { name: 'Đăng nhập', exact: true })).toBeVisible();
});

test('platform login completes MFA before disclosing recovery codes', async ({ page }) => {
  await page.route('**/api/hm/auth/login', route => route.fulfill({ json: { mfa_required: true, challenge: token, enrollment_required: true } }));
  await page.route('**/api/hm/auth/mfa/setup', route => route.fulfill({ json: { secret: 'SYNTHETICSETUPKEY' } }));
  await page.route('**/api/hm/auth/mfa/verify', route => route.fulfill({ json: { role: 'DEV', recovery_codes: ['synthetic-recovery-one', 'synthetic-recovery-two'] } }));
  await page.goto('/staff/login');
  await page.getByLabel('Email hoặc tên đăng nhập').fill('operator@synthetic.invalid');
  await page.getByLabel('Mật khẩu', { exact: true }).fill('synthetic-password-only');
  await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Xác thực tài khoản nền tảng' })).toBeVisible();
  await page.getByLabel('Mã xác thực', { exact: true }).fill('123456');
  await page.getByRole('button', { name: 'Xác thực', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Lưu mã khôi phục' })).toBeVisible();
  await expect(page.getByText('synthetic-recovery-one', { exact: false })).toBeVisible();
  await expect(page).toHaveURL(/\/staff\/login$/);
});

test('password reset supports MFA recovery proof and clears it after success', async ({ page }) => {
  let submitted;
  await page.route('**/api/hm/auth/reset', route => {
    submitted = route.request().postDataJSON();
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto('/staff/reset#token=' + token);
  await page.getByLabel('Mật khẩu mới', { exact: true }).fill('synthetic-password-only');
  await page.getByLabel('Dùng mã khôi phục MFA', { exact: true }).check();
  await page.getByLabel('Mã khôi phục MFA', { exact: true }).fill('synthetic-mfa-recovery-code');
  await page.getByRole('button', { name: 'Xác nhận', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Mật khẩu đã được cập nhật');
  expect(submitted).toEqual({ token, password: 'synthetic-password-only', code: 'synthetic-mfa-recovery-code', recovery: true });
  await expect(page.getByLabel('Mã khôi phục MFA', { exact: true })).toHaveCount(0);
});
