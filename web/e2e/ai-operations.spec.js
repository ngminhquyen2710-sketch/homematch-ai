import { test, expect } from "@playwright/test";

const traceId = "a".repeat(32);
const empty = { items: [], total: 0, next_cursor: null };
const overview = {
  counts: { runs: 1, errors: 0, manual: 0, terminal: 1, incomplete: 0, p50_ms: 150, p95_ms: 150 },
  attempts: { attempts: 1, input_tokens: 10, output_tokens: 2, token_coverage: 1 },
  metrics: { error_rate: { value: 0, numerator: 0, denominator: 1 }, fallback_rate: { value: 0, numerator: 0, denominator: 1 },
    helpfulness: { value: null, numerator: 0, denominator: 0 }, recommendation_ctr: { value: null, numerator: 0, denominator: 0 } },
  collection: { collection: "best_effort", pending: 0, dropped: 0, failed: 0 }, trend: [], freshness: "2026-10-02T00:00:00Z",
};
async function mock(page, initialRole = null) {
  let actor = initialRole ? { id: "test", username: "external_dev", role: initialRole } : null;
  let logoutFails = false;
  let conflict = false;
  let settings = { assistance_enabled: true, daily_call_limit: 100, version: 1, updated_at: "2026-10-02T00:00:00Z" };
  const writes = [];
  await page.route("**/api/hm/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/hm", "");
    let data = empty, status = 200;
    if (path === "/auth/me") { data = actor || { detail: "Session expired" }; status = actor ? 200 : 401; }
    else if (path === "/auth/login") data = actor = { id: "test", username: "external_dev", role: "DEV" };
    else if (path === "/auth/logout") {
      if (logoutFails) { status = 503; data = { detail: "Unavailable" }; }
      else { actor = null; data = { ok: true }; }
    } else if (path === "/dev/ai/overview") data = overview;
    else if (path === "/dev/ai/traces") data = { items: [{ id: traceId, service: "main-api", operation: "synthetic.find", outcome: "COMPLETED", duration_ms: 150, provider_attempts: 1, started_at: "2026-10-02T00:00:00Z" }], next_cursor: null };
    else if (path === "/dev/ai/traces/" + traceId) data = {
      trace: { id: traceId, operation: "synthetic.find", environment: "test", outcome: "COMPLETED", duration_ms: 150, attributes: { output: { route_path: ["classify", "extract", "match"] } } },
      spans: [{ id: "span1", operation: "node.extract", service: "main-api", duration_ms: 100, outcome: "COMPLETED", attributes: { output: { bedrooms: 2 } } }], attempts: [], feedback: [], events: [],
    }; else if (path === "/staff/ai/settings") {
      if (request.method() === "PATCH") {
        writes.push(request.postDataJSON());
        if (conflict) { status = 409; data = { detail: "Cài đặt đã thay đổi. Tải lại để so sánh trước khi lưu." }; }
        else settings = { ...settings, ...request.postDataJSON(), version: settings.version + 1 };
      }
      if (status === 200) data = { settings, operator_ceiling: 10000 };
    } else if (path === "/staff/ai/summary") data = {
      usage: { day: "2026-10-02", attempts: 5, remaining: 95, succeeded: 5, failed: 0, uncertain: 0, legacy_reserved: 0, reset_at: "2026-10-02T17:00:00Z" },
      status: "UNKNOWN", services: [], trend: [],
    }; else if (path === "/staff/ai/settings/history") data = { items: [] };
    else if (path.startsWith("/dev/ai/")) data = empty;
    else if (path === "/capabilities") data = { consultation_mode: "HUMAN", customer_ai_enabled: false };
    await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
  });
  return { failLogout: () => { logoutFails = true; }, restoreLogout: () => { logoutFails = false; }, conflict: () => { conflict = true; }, writes };
}

test("DEV login redirects to diagnostics, detail opens, logout clears the workspace", async ({ page }) => {
  await mock(page);
  await page.goto("/staff/login");
  await page.getByLabel("Email hoặc tên đăng nhập", { exact: true }).fill("external_dev");
  await page.getByLabel("Mật khẩu", { exact: true }).fill("synthetic-password");
  await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
  await expect(page).toHaveURL(/\/dev\/ai-logs/);
  await expect(page.getByRole("heading", { name: "AI Logs & Traces" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Nhân viên", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Traces", exact: true }).click();
  await page.getByRole("button", { name: "aaaaaaaaaaaa…" }).click();
  await expect(page.getByRole("heading", { name: "Trace · synthetic.find" })).toBeVisible();
  await page.getByRole("button", { name: "node.extract", exact: true }).click();
  await expect(page.getByText(/"bedrooms": 2/)).toBeVisible();
  await page.screenshot({ path: "../data/ai-operations-dev-desktop.png", fullPage: true });
  await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
  await expect(page).toHaveURL(/\/staff\/login/);
  await expect(page.getByRole("heading", { name: "AI Logs & Traces" })).toHaveCount(0);
});

test("DEV cannot open staff pages and logout failure hides all trace data", async ({ page }) => {
  const controls = await mock(page, "DEV");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/staff/properties");
  await expect(page).toHaveURL(/\/dev\/ai-logs/);
  await expect(page.getByRole("button", { name: "Đăng xuất", exact: true })).toBeVisible();
  await page.screenshot({ path: "../data/ai-operations-dev-mobile.png", fullPage: true });
  controls.failLogout();
  await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
  await expect(page.locator("#hm-page-content").getByRole("alert")).toContainText("Chưa xác nhận được đăng xuất");
  await expect(page.getByRole("heading", { name: "AI Logs & Traces" })).toHaveCount(0);
  controls.restoreLogout();
  await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
  await expect(page).toHaveURL(/\/staff\/login/);
});

test("owner settings save only authoritative values and show conflicts", async ({ page }) => {
  const controls = await mock(page, "ADMIN");
  await page.goto("/staff/ai-assistant");
  await expect(page.getByRole("heading", { name: "AI Assistant", exact: true })).toBeVisible();
  await page.getByLabel("Giới hạn calls mỗi ngày").fill("25");
  await page.getByLabel("Bật trợ lý AI").uncheck();
  await page.getByRole("button", { name: "Lưu cài đặt" }).click();
  await expect(page.getByRole("status")).toContainText("Đã lưu");
  expect(controls.writes[0]).toEqual({ version: 1, assistance_enabled: false, daily_call_limit: 25 });
  controls.conflict();
  await page.getByLabel("Giới hạn calls mỗi ngày").fill("30");
  await page.getByRole("button", { name: "Lưu cài đặt" }).click();
  await expect(page.locator("#hm-page-content").getByRole("alert")).toContainText("Cài đặt đã thay đổi");
  await expect(page.getByLabel("Giới hạn calls mỗi ngày")).toHaveValue("30");
  await page.screenshot({ path: "../data/ai-operations-owner.png", fullPage: true });
});

test("Admin diagnostics deep link redirects to allowed home", async ({ page }) => {
  await mock(page, "ADMIN");
  await page.goto("/dev/ai-logs?trace=" + traceId);
  await expect(page).toHaveURL(/\/staff$/);
  await expect(page.getByRole("heading", { name: "AI Logs & Traces" })).toHaveCount(0);
});
