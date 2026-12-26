import { test, expect } from "@playwright/test";

test.describe("Header and Price Range Slider enhancements", () => {
  test.beforeEach(async ({ page }) => {
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      const status = path === '/auth/me' ? 401 : 200;
      const data = path === '/catalog/projects' ? { projects: [] }
        : path === '/catalog/filters' ? { districts: [] }
        : path === '/capabilities' ? { customer_ai_enabled: false }
        : { items: [], total: 0, next_offset: null };
      await route.fulfill({ status, json: data });
    });
  });
  test("1. Price range slider allows adjusting lower and upper bounds", async ({ page }) => {
    await page.goto("/homes");
    await expect(page.getByRole("heading", { name: "Khám Phá Căn Hộ Và Nhà Ở" })).toBeVisible();

    const filterBtn = page.getByRole("button", { name: "Bộ lọc", exact: true });
    await expect(filterBtn).toBeVisible();
    await filterBtn.click();

    const minSlider = page.getByLabel("Khoảng giá cận dưới");
    const maxSlider = page.getByLabel("Khoảng giá cận trên");

    await expect(minSlider).toBeVisible();
    await expect(maxSlider).toBeVisible();

    // Verify initial badge text
    await expect(page.locator(".price-range-badge")).toContainText("Tất cả mức giá");

    // Adjust lower bound to 3.0 tỷ (3000000000)
    await minSlider.evaluate((el) => {
      const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
      nativeSetter.call(el, "3000000000");
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    });

    // Verify range badge updated
    await expect(page.locator(".price-range-badge")).toContainText("3 tỷ VNĐ");

    // Verify chip appeared
    await expect(page.locator(".filter-chips")).toContainText("3 tỷ VNĐ");

    // Adjust upper bound to 4.0 tỷ (4000000000)
    await maxSlider.evaluate((el) => {
      const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
      nativeSetter.call(el, "4000000000");
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    });

    await expect(page.locator(".price-range-badge")).toContainText("4 tỷ VNĐ");

    // Click reset button
    await page.getByRole("button", { name: "Đặt lại bộ lọc" }).click();
    await expect(page.locator(".price-range-badge")).toContainText("Tất cả mức giá");
  });

  test("2. Header omits the projects section shortcut", async ({ page }) => {
    await page.goto("/homes");

    const navigation = page.getByRole("navigation", { name: "Điều hướng chính" });
    await expect(navigation).toBeVisible();
    await expect(navigation.getByRole("link", { name: "Dự án", exact: true })).toHaveCount(0);
  });

  test("3. Phone number is removed from the header", async ({ page }) => {
    await page.goto("/");
    // Header should not contain hotline button or phone number
    await expect(page.locator(".site-header").getByText("7300 8899")).toHaveCount(0);
    await expect(page.locator(".site-header").getByRole("link", { name: /028/ })).toHaveCount(0);
  });

  test("4. Workspace action appears only for a selected authenticated agency", async ({ page }) => {
    await page.goto('/agency');
    const actions = page.locator('.hm-header-actions');
    await expect(actions.getByRole('link', { name: 'Đăng nhập', exact: true })).toBeVisible();
    await expect(actions.locator('a[href="/workspace"]')).toHaveCount(0);

    const actor = { id: 'synthetic-owner', role: 'ADMIN', tenant_mode: true,
      membership_id: 'synthetic-membership', membership_role: 'OWNER', permissions: {} };
    await page.route('**/api/hm/auth/me', route => route.fulfill({ json: actor }));
    await page.reload();
    await expect(actions.getByRole('link', { name: 'Mở workspace', exact: true })).toHaveAttribute('href', '/workspace');
    await expect(actions.getByRole('link', { name: 'Đăng nhập', exact: true })).toHaveCount(0);
    await page.goto('/docs');
    await expect(actions.getByRole('link', { name: 'Mở workspace', exact: true })).toBeVisible();
    await page.goto('/homes');
    await expect(page.locator('.hm-header')).toBeVisible();
  });
});
