import { test, expect } from '@playwright/test';

for (const [key, label, role, landing] of [['0', 'Quản trị viên', 'ADMIN', '/staff'], ['1', 'Chuyên viên Hoàng', 'SALE', '/staff/chat'], ['2', 'Chuyên viên Quyên', 'SALE', '/staff/chat']]) {
  test(`demo button ${label} enters the existing agency and starts the guide`, async ({ page }) => {
    let signedIn = false;
    let show = true;
    const writes = [];
    const profile = { id: 'shared-account', username: label, role, tenant_mode: true,
      membership_id: 'legacy-member', membership_role: role === 'ADMIN' ? 'OWNER' : 'SALE',
      tenant_name: 'HomeMatch', sales_capability: role === 'SALE', permissions: {}, memberships: [] };
    await page.route('**/api/hm/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace('/api/hm', '');
      let data = { items: [], conversations: [], total: 0 };
      if (path === '/staff/overview') data = { projects: 0, properties: 0, open: 0, closed: 0, unassigned: 0 };
      if (request.method() !== 'GET') writes.push(path);
      if (path === '/auth/me') {
        if (!signedIn) return route.fulfill({ status: 401, json: { detail: 'Sign in' } });
        data = { ...profile, show_first_login_guide: show };
      }
      if (path === '/auth/demo') {
        if (request.method() === 'GET') data = { accounts: [{ key, label }] };
        else {
          expect(request.postDataJSON()).toEqual({ account: key });
          signedIn = true;
          data = { ...profile, show_first_login_guide: true };
        }
      }
      if (path === '/auth/guide/dismiss') { show = false; data = { ok: true }; }
      await route.fulfill({ json: data });
    });
    await page.goto('/staff/login');
    await expect(page.getByLabel('Mật khẩu', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: `Demo · ${label}`, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${landing}$`));
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.getByRole('dialog').getByRole('button', { name: 'Bỏ qua' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.getByRole('button', { name: 'Hướng dẫn giao diện' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    expect(writes).toEqual(['/auth/demo', '/auth/guide/dismiss']);
  });
}

async function setup(page, { role = 'ADMIN', first = true, tenant = false } = {}) {
  let show = first;
  let fail = false;
  const writes = [];
  const profile = () => ({ id: 'guide-user', username: 'guide-user', role, show_first_login_guide: show,
    ...(tenant ? { tenant_mode: true, membership_id: 'member', membership_role: role,
      tenant_name: 'Đại lý kiểm thử', sales_capability: role === 'SALE', permissions: { team_read: role === 'ADMIN', ai_manage: role === 'ADMIN' } } : {}) });
  await page.route('**/api/hm/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace('/api/hm', '');
    let data = { items: [], conversations: [], total: 0, next_offset: null };
    if (request.method() !== 'GET') writes.push(path);
    if (path === '/auth/me') data = profile();
    if (path === '/staff/overview') data = { projects: 0, properties: 0, open: 0, closed: 0, unassigned: 0 };
    if (path === '/auth/guide/dismiss') {
      if (fail) return route.fulfill({ status: 503, json: { detail: 'Unavailable' } });
      show = false; data = { ok: true };
    }
    await route.fulfill({ status: 200, json: data });
  });
  return { writes, fail: value => { fail = value; } };
}

for (const role of ['ADMIN', 'SALE']) {
  test(`${role}: first login, refresh, skip and replay`, async ({ page }) => {
    const state = await setup(page, { role });
    await page.goto('/staff');
    const guide = page.getByRole('dialog');
    await expect(guide).toBeVisible();
    await expect(guide).toContainText(role === 'ADMIN' ? 'quản trị viên' : 'chuyên viên');
    await expect(page.locator('.first-login-guide-target')).toHaveCount(1);
    await page.reload();
    await expect(guide).toBeVisible();
    await guide.getByRole('button', { name: 'Tiếp theo' }).click();
    await expect(guide).toContainText('Dự án');
    await guide.getByRole('button', { name: 'Quay lại' }).click();
    await expect(guide).toContainText('Tổng quan');
    await guide.getByRole('button', { name: 'Bỏ qua' }).click();
    await expect(guide).toHaveCount(0);
    await page.reload();
    await expect(guide).toHaveCount(0);
    await page.getByRole('button', { name: 'Hướng dẫn giao diện' }).click();
    await expect(guide).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(guide).toHaveCount(0);
    expect(state.writes.every(path => path === '/auth/guide/dismiss')).toBe(true);
  });
}

test('returning and old profiles stay normal; guide can be opened manually', async ({ page }) => {
  await setup(page, { first: false });
  await page.goto('/staff');
  await expect(page.getByRole('button', { name: 'Hướng dẫn giao diện' })).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('save failure retains guide with retry; finishing saves dismissal', async ({ page }) => {
  const state = await setup(page);
  state.fail(true);
  await page.goto('/staff');
  const guide = page.getByRole('dialog');
  await guide.getByRole('button', { name: 'Bỏ qua' }).click();
  await expect(guide.getByRole('alert')).toContainText('Chưa lưu được');
  state.fail(false);
  for (let step = 0; step < 20 && await guide.getByRole('button', { name: 'Tiếp theo', exact: true }).count(); step++) {
    await guide.getByRole('button', { name: 'Tiếp theo', exact: true }).click();
  }
  await guide.getByRole('button', { name: 'Hoàn tất' }).click();
  await expect(guide).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Hướng dẫn giao diện' })).toBeFocused();
});

test('admin can navigate and open a form while action explanations update', async ({ page }) => {
  await setup(page);
  await page.goto('/staff');
  await page.locator('.staff-nav a[href="/staff/projects"]').click();
  await expect(page.getByRole('button', { name: 'Thêm dự án', exact: true })).toHaveAttribute('title', /Mở biểu mẫu/);
  await page.getByRole('button', { name: 'Thêm dự án', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Lưu dự án', exact: true })).toHaveAttribute('title', /Lưu thông tin/);
  await expect(page.getByRole('dialog')).toBeVisible();
});

for (const width of [1440, 375]) {
  test(`agency sale guide at ${width}px explains visible actions only`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 850 });
    await setup(page, { role: 'SALE', tenant: true });
    await page.goto('/staff/projects');
    const guide = page.getByRole('dialog');
    await expect(guide).toBeVisible();
    await expect(guide).toContainText('Dự án');
    await expect(page.locator('.first-login-guide-target')).toHaveAttribute('href', '/staff/projects');
    await page.screenshot({ path: testInfo.outputPath(`sale-guide-${width}.png`), fullPage: true });
    const bounds = await guide.boundingBox();
    expect(bounds.x).toBeGreaterThanOrEqual(0);
    expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
    await guide.getByRole('button', { name: 'Tiếp theo' }).click();
    await expect(guide).toContainText('Bất động sản');
    await expect(page.locator('a[href="/staff/accounts"]')).toHaveCount(0);
  });
}
