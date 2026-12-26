import { test, expect } from "@playwright/test";

async function mockChat(page, { sessionLimited = false, messageLimited = false, sseLimited = false } = {}) {
  let sessionAttempts = 0;
  let messageAttempts = 0;
  let streamAttempts = 0;
  await page.route("https://fonts.googleapis.com/**", (route) => route.fulfill({ body: "", contentType: "text/css" }));
  await page.route("https://fonts.gstatic.com/**", (route) => route.abort());
  await page.route("**/api/hm/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const limited = () => route.fulfill({ status: 429, headers: { "Retry-After": "2" },
      json: { detail: "HTTP_429_INTERNAL_RATE_LIMIT_KEY" } });
    if (path.endsWith("/customer/session")) {
      sessionAttempts++;
      if (sessionLimited && sessionAttempts === 1) return limited();
      return route.fulfill({ status: 201, json: { session_id: "guest", conversation_id: "conversation" } });
    }
    if (path.endsWith("/messages")) {
      if (request.method() === "POST") {
        messageAttempts++;
        if (messageLimited && messageAttempts === 1) return limited();
        return route.fulfill({ status: 201, json: { ...request.postDataJSON(), id: "saved", sender_role: "CUSTOMER", kind: "TEXT" } });
      }
      return route.fulfill({ json: { messages: [] } });
    }
    if (path.endsWith("/events")) {
      streamAttempts++;
      return route.fulfill({ contentType: "text/event-stream", body: sseLimited && streamAttempts === 1 ?
        'event: rate.limited\ndata: {"retry_after":2}\n\n' : ": heartbeat\n\n" });
    }
    if (path.endsWith("/conversations/conversation")) return route.fulfill({ json: { id: "conversation", assigned_sale_name: "Chuyên viên" } });
    return route.fulfill({ json: {} });
  });
  return { sessions: () => sessionAttempts, messages: () => messageAttempts, streams: () => streamAttempts };
}

test("live connection throttling shows a cooldown and delays reconnection", async ({ page }) => {
  const attempts = await mockChat(page, { sseLimited: true });
  await page.goto("/chat");
  await expect(page.getByRole("dialog")).toBeVisible();
  expect(attempts.streams()).toBe(1);
  await expect.poll(attempts.streams, { timeout: 5000 }).toBeGreaterThanOrEqual(2);
});

test("session cooldown explains recovery and retries only when requested", async ({ page }) => {
  const attempts = await mockChat(page, { sessionLimited: true });
  await page.goto("/chat");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("heading")).toHaveText("Vui lòng chờ một chút");
  await expect(dialog).not.toContainText("HTTP_429");
  await expect(dialog.getByRole("button", { name: "Tiếp tục", exact: true })).toBeEnabled({ timeout: 5000 });
  expect(attempts.sessions()).toBe(1);
  await dialog.getByRole("button", { name: "Tiếp tục", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await expect.poll(attempts.sessions).toBe(2);
});

for (const width of [1440, 375]) {
  test(`message cooldown preserves draft and fits ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const attempts = await mockChat(page, { messageLimited: true });
    await page.goto("/chat");
    const composer = page.getByPlaceholder("Nhập nội dung trao đổi cùng chuyên viên (nhấn Enter để gửi)...");
    await composer.fill("Tôi cần tư vấn căn hộ hai phòng ngủ.");
    await page.getByRole("button", { name: "Gửi", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(composer).toHaveValue("Tôi cần tư vấn căn hộ hai phòng ngủ.");
    await expect(page.getByText("✓ Đã gửi", { exact: true })).toHaveCount(0);
    await expect(dialog).not.toContainText("429");
    await expect(page.getByRole("button", { name: "Vui lòng chờ", exact: true })).toBeDisabled();
    const box = await dialog.boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    await page.screenshot({ path: `../outputs/rate-limit-${width}.png` });
    await expect(dialog.getByRole("button", { name: "Tiếp tục", exact: true })).toBeEnabled({ timeout: 5000 });
    expect(attempts.messages()).toBe(1);
    await dialog.getByRole("button", { name: "Tiếp tục", exact: true }).click();
    await page.getByRole("button", { name: "Gửi", exact: true }).click();
    await expect(composer).toHaveValue("");
    await expect(page.getByText("✓ Đã gửi", { exact: true })).toBeVisible();
    expect(attempts.messages()).toBe(2);
  });
}
