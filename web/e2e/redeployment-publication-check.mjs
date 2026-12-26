// Supplemental live check: reuse AI-01's existing conversation and cached analysis.
// Rule fallback remains a failed AI evaluation even if publication works.
import { chromium, expect } from '@playwright/test';
import fs from 'node:fs/promises';

const dir = '../submission/gate2/ai-flow';
const prior = JSON.parse(await fs.readFile(`${dir}/AI-01.json`, 'utf8'));
const browser = await chromium.launch({ headless: true });
const context = await browser.newContext();
const origin = prior.origin;
const result = { executed_at: new Date().toISOString(), conversation_id: prior.conversation_id,
  scope: 'Supplemental title/publication and same-snapshot reuse check; not successful LLM evidence', mocked: false };
try {
  const login = await context.request.post(`${origin}/api/hm/auth/login`, {
    headers: { Origin: origin, 'X-HomeMatch': '1' },
    data: { username: process.env.GATE2_SALE_USERNAME, password: process.env.GATE2_SALE_PASSWORD },
  });
  expect(login.status()).toBe(200);
  const page = await context.newPage();
  await page.goto(`${origin}/staff/chat`);
  await page.getByRole('button').filter({ hasText: `#${prior.conversation_id.slice(0, 8)}` }).click();
  const found = page.waitForResponse(r => r.request().method() === 'POST'
    && new URL(r.url()).pathname === '/api/hm/sale-ai/find');
  await page.getByRole('button', { name: 'Tìm căn theo nhu cầu' }).click();
  const response = await found;
  result.search = { status: response.status(), output: await response.json() };
  expect(response.status()).toBe(200);
  expect(result.search.output.analysis_trace_id).toBe(prior.runs[0].output.analysis_trace_id);
  expect(result.search.output.chat_analysis_reused).toBe(true);
  const panel = page.locator('.sale-ai');
  for (const item of result.search.output.recommendations) {
    await expect(panel.getByRole('link', { name: item.apartment.title, exact: true })).toBeVisible();
  }
  await expect(panel).not.toContainText('Mã 179030238');
  const sent = page.waitForResponse(r => r.request().method() === 'POST'
    && new URL(r.url()).pathname.endsWith('/send-properties'));
  await page.getByRole('button', { name: /📤 Gửi .*căn cho khách/ }).click();
  const publication = await sent;
  result.publication = { status: publication.status(), output: await publication.json() };
  expect(publication.status()).toBe(201);
  const readback = await context.request.get(`${origin}/api/hm/conversations/${prior.conversation_id}/messages`);
  expect(readback.ok()).toBeTruthy();
  result.persisted_messages = (await readback.json()).messages;
  const recommendation = result.persisted_messages.find(m => m.kind === 'RECOMMENDATION');
  expect(recommendation).toBeTruthy();
  expect(recommendation.payload.items.length).toBeGreaterThan(0);
  for (const item of recommendation.payload.items) {
    expect(item.title).toBeTruthy();
    expect(item.unit_id).not.toBe('[CCCD]');
  }
  await panel.screenshot({ path: `${dir}/publication-check-sale.png` });
  result.passed = true;
} catch (error) {
  result.passed = false;
  result.failure = error.message;
  process.exitCode = 1;
} finally {
  await fs.writeFile(`${dir}/publication-check.json`, JSON.stringify(result, null, 2) + '\n');
  await context.close();
  await browser.close();
}
console.log(JSON.stringify({ passed: result.passed, failure: result.failure,
  reused: result.search?.output.chat_analysis_reused, publication_status: result.publication?.status }));
