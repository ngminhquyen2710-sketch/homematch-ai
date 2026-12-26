import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';

const plans = JSON.parse(readFileSync(new URL('../lib/subscription-plans.json', import.meta.url), 'utf8'));

async function ancillaryOrFail(route) {
  const request = route.request(), path = new URL(request.url()).pathname;
  if (request.method() === 'GET' && path === '/api/hm/auth/me')
    return route.fulfill({status:401,json:{detail:'Anonymous'}});
  if (request.method() === 'GET' && path === '/api/hm/customer/assistant-settings')
    return route.fulfill({json:{enabled:false}});
  if (request.method() === 'GET' && path === '/api/hm/catalog/media')
    return route.fulfill({json:{items:[]}});
  throw new Error('Unexpected business request: ' + request.method() + ' ' + path);
}

// UI fixtures only: these tests do not certify authentication, RLS or settlements.
test.describe('HomeMatch audit UI regression fixtures', () => {

  test('TC-CAT-01: [Happy Path] Khám phá kho căn hộ và bộ lọc thuộc tính', async ({ page }, testInfo) => {
    const unit = {
      id: 'P-AUDIT-01', project_id: 'DEMO-PRJ', project_name: 'Vinhomes Central Park',
      property_type: 'APARTMENT', price: 3500000000, bedrooms: 2, area: 75.5, floor: 18,
      district: 'Bình Thạnh', availability: 'AVAILABLE', published: true, media: [],
      amenities: ['pool', 'park', 'gym'], description: 'Căn hộ 2PN tầng cao view công viên, đầy đủ tiện ích.'
    };

    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      let data = {};
      if (path === '/auth/me') return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
      if (path === '/catalog/projects') data = { projects: [{ id: 'DEMO-PRJ', name: unit.project_name, district: unit.district }] };
      else if (path === '/catalog/filters') data = { districts: [unit.district] };
      else if (path === '/catalog/properties') data = { items: [unit, { ...unit, id: 'P-AUDIT-02', bedrooms: 1, project_name: 'Other fixture' }], total: 2, next_offset: null };
      else if (path === '/catalog/properties/' + unit.id) data = unit;
      else if (path === '/capabilities') data = { customer_ai_enabled: false, consultation_mode: 'HUMAN' };
      else throw new Error('Unexpected catalog request: ' + path);
      await route.fulfill({ json: data });
    });

    await page.goto('/homes');
    await expect(page.locator('.property-card')).toHaveCount(2);
    await expect(page.getByText('Vinhomes Central Park', { exact: true })).toBeVisible();

    await page.getByRole('button', { name: 'Bộ lọc', exact: true }).click();
    await page.getByRole('button', { name: /Số phòng ngủ/ }).click();
    await page.getByRole('option', { name: '2 Phòng ngủ', exact: true }).click();
    await expect(page.locator('.property-card')).toHaveCount(1);

    await page.screenshot({ path: testInfo.outputPath('audit-catalog-filtered.png'), fullPage: true });

    await page.getByRole('button', { name: /Số phòng ngủ/ }).click();
    await page.getByRole('option', { name: '3+ Phòng ngủ', exact: true }).click();
    await expect(page.locator('.property-card')).toHaveCount(0);
    await page.getByRole('button', { name: /Xóa bộ lọc/ }).first().click();
    await expect(page.locator('.property-card')).toHaveCount(2);
    await page.getByRole('button', { name: /Số phòng ngủ/ }).click();
    await page.getByRole('option', { name: '2 Phòng ngủ', exact: true }).click();

    await page.getByRole('link', { name: 'Xem chi tiết', exact: true }).click();
    await expect(page).toHaveURL(new RegExp('/homes/' + unit.id + '$'));
    await expect(page.getByRole('heading', { level: 1 })).toContainText('P-AUDIT-01');
    await page.screenshot({ path: testInfo.outputPath('audit-catalog-detail.png'), fullPage: true });
  });

  test('TC-CAT-02: [UI fixture] Kho công khai rỗng', async ({ page }, testInfo) => {
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      if (path === '/auth/me') return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
      if (path === '/catalog/projects') return route.fulfill({ json: { projects: [] } });
      if (path === '/catalog/filters') return route.fulfill({ json: { districts: [] } });
      if (path === '/catalog/properties') return route.fulfill({ json: { items: [], properties: [], total: 0, next_offset: null } });
      if (path === '/capabilities') return route.fulfill({ json: { customer_ai_enabled: false, consultation_mode: 'HUMAN' } });
      return ancillaryOrFail(route);
    });

    await page.goto('/homes');
    await expect(page.getByText(/Không tìm thấy căn hộ nào phù hợp|Chưa có căn hộ/i)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-catalog-empty.png'), fullPage: true });
  });

  test('TC-BUYER-01: [Happy Path & State] Luồng hội thoại khách hàng và mở tư vấn', async ({ page }, testInfo) => {
    const messages = [];
    await page.addInitScript(() => {
      window.EventSource = class {
        constructor() { setTimeout(() => this.onopen?.(), 0); }
        addEventListener() {}
        close() {}
      };
    });

    await page.route('**/api/hm/**', async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace('/api/hm', '');
      if (path === '/auth/me') return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
      if (path === '/capabilities') return route.fulfill({ json: { customer_ai_enabled: false, consultation_mode: 'HUMAN' } });
      if (path === '/customer/session') return route.fulfill({ status: 201, json: { conversation_id: 'conv-audit-1', session_id: 'guest-audit-1' } });
      if (path === '/conversations/conv-audit-1') return route.fulfill({ json: { id: 'conv-audit-1', assigned_sale_id: 'sale-1', assigned_sale_name: 'Chuyên viên kiểm định' } });
      if (path === '/conversations/conv-audit-1/messages') {
        if (req.method() === 'POST') {
          const body = req.postDataJSON();
          const msg = { ...body, id: 'msg-' + (messages.length + 1), seq: messages.length + 1, sender_role: 'CUSTOMER', kind: 'TEXT', text: body.text, content: body.text, created_at: new Date().toISOString() };
          messages.push(msg);
          return route.fulfill({ status: 201, json: msg });
        }
        return route.fulfill({ json: { messages } });
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/chat');
    await expect(page.getByText('Bạn đang tìm một căn hộ như thế nào?')).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-buyer-chat-open.png'), fullPage: true });

    const input = page.getByRole('textbox', { name: 'Nội dung trao đổi cùng chuyên viên' });
    await input.fill('Tôi cần căn 2 phòng ngủ ngân sách 3.5 tỷ tại Bình Thạnh.');
    await page.getByRole('button', { name: 'Gửi' }).click();

    await expect(page.getByText('Tôi cần căn 2 phòng ngủ ngân sách 3.5 tỷ tại Bình Thạnh.')).toBeVisible();
    await expect(page.getByText('✓ Đã gửi')).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-buyer-chat-sent.png'), fullPage: true });
  });

  test('TC-BUYER-02: [Resilience] Xử lý lỗi mạng khi gửi tin nhắn phía khách hàng', async ({ page }, testInfo) => {
    let shouldFail = true;
    const submitted = [], messages = [];
    await page.addInitScript(() => {
      window.EventSource = class {
        constructor() { setTimeout(() => this.onopen?.(), 0); }
        addEventListener() {}
        close() {}
      };
    });

    await page.route('**/api/hm/**', async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace('/api/hm', '');
      if (path === '/auth/me') return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
      if (path === '/capabilities') return route.fulfill({ json: { customer_ai_enabled: false, consultation_mode: 'HUMAN' } });
      if (path === '/customer/session') return route.fulfill({ status: 201, json: { conversation_id: 'conv-fail-1', session_id: 'guest-fail-1' } });
      if (path === '/conversations/conv-fail-1') return route.fulfill({ json: { id: 'conv-fail-1', assigned_sale_id: 'sale-1', assigned_sale_name: 'Chuyên viên' } });
      if (path === '/conversations/conv-fail-1/messages') {
        if (req.method() === 'POST') submitted.push(req.postDataJSON());
        if (req.method() === 'POST' && shouldFail) {
          shouldFail = false;
          return route.fulfill({ status: 503, json: { detail: 'Dịch vụ tạm thời quá tải.' } });
        }
        if (req.method() === 'POST') {
          const body = req.postDataJSON();
          const msg = { ...body, id: 'recovered-1', seq: 1, sender_role: 'CUSTOMER', kind: 'TEXT', created_at: new Date().toISOString() };
          messages.push(msg);
          return route.fulfill({ status: 201, json: msg });
        }
        return route.fulfill({ json: { messages } });
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/chat');
    const input = page.getByRole('textbox', { name: 'Nội dung trao đổi cùng chuyên viên' });
    await input.fill('Tin nhắn thử nghiệm lỗi kết nối mạng.');
    await page.getByRole('button', { name: 'Gửi' }).click();

    await expect(page.getByText('Chưa xác nhận gửi thành công')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Thử gửi lại' })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-buyer-network-error.png'), fullPage: true });
    await page.getByRole('button', { name: 'Thử gửi lại' }).click();
    await expect(page.getByText('✓ Đã gửi')).toBeVisible();
    expect(submitted).toHaveLength(2);
    expect(submitted[1].client_message_id).toBe(submitted[0].client_message_id);
    expect(messages).toHaveLength(1);
    await page.reload();
    await expect(page.getByText('Tin nhắn thử nghiệm lỗi kết nối mạng.', { exact: true })).toHaveCount(1);
  });

  test('TC-SALE-01: [Happy Path & HITL] Quy trình tư vấn chuyên viên đầy đủ', async ({ page }, testInfo) => {
    const meta = { id: 'audit-sale-conv', session_id: 'sess-1', ticket_id: 't-1', assigned_sale: 'sale-auditor', status: 'OPEN', ticket_version: 1, requirement_version: null, version: 1, last_message_seq: 0 };
    let profile = null, proposal = null, draft = null, publication = null;
    let delivered = null, linkExpiry = null;
    const property = { unit_id: 'u-audit-1', unit_version: 1, title: 'Căn hộ Masteri Centre Point', price: 3200000000, bedrooms: 2, area: 72, district: 'Thủ Đức', evidence: {}, match_assessment: null };

    await page.addInitScript(() => { window.EventSource = class { addEventListener() {} close() {} }; });
    await page.route('**/api/hm/**', async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace('/api/hm', '');
      const method = req.method();
      const body = ['POST', 'PUT'].includes(method) ? req.postDataJSON() : null;

      if (path === '/auth/me') return route.fulfill({ json: { id: 'sale-auditor', username: 'Auditor Sale', role: 'SALE', tenant_mode: true, membership_id: 'm1', membership_role: 'SALE', sales_capability: true, permissions: { sales: true }, memberships: [] } });
      if (path === '/sale/consultation-workflow') return route.fulfill({ json: { enabled: true } });
      if (path === '/sale/conversations') return route.fulfill({ json: { conversations: [{ ...meta, latest_text: 'Yêu cầu tư vấn kiểm định', unread_count: 0 }], total: 1, next_offset: null } });
      if (path === '/sale/conversations/unread') return route.fulfill({ json: { conversations: 0, messages: 0 } });
      if (path === '/sale-ai/availability') return route.fulfill({ json: { mode: 'OFF', available: false } });
      if (path === '/conversations/audit-sale-conv') return route.fulfill({ json: meta });
      if (path.endsWith('/messages')) return route.fulfill({ json: { messages: [], next_before_seq: null } });
      if (path.endsWith('/read')) return route.fulfill({ json: { last_read_seq: 0 } });
      if (path.endsWith('/workflow')) {
        return route.fulfill({ json: {
          conversation: meta, intake: { intake: 'Khách cần căn 2PN dưới 3.5 tỷ.' },
          requirement: profile ? { version: 1, profile, confirmation_kind: 'SALE_EXTERNAL' } : null,
          proposal, draft, publication, follow_ups: [],
          sharing: { link_max_days: 7, expires_at: linkExpiry, delivered_at: delivered, opened_at: null },
          business_status: { state: publication ? 'APPROVED_AWAITING_SHARING' : draft ? 'AWAITING_SALE_REVIEW' : profile ? 'READY_TO_SEARCH' : 'NEEDS_CLARIFICATION' }
        }});
      }
      if (path.endsWith('/criteria/patch')) { proposal = { id: 'p-1', version: 1, profile: body.patch }; return route.fulfill({ json: { proposal_id: 'p-1', version: 1 } }); }
      if (path.endsWith('/criteria/external-confirm')) { profile = proposal.profile; expect(profile).toMatchObject({budget_basis:'PROPERTY_PRICE',budget_limit:'FIRM'}); proposal = null; meta.requirement_version = 1; meta.ticket_version = 2; return route.fulfill({ json: { status: 'CONFIRMED', requirement_version: 1 } }); }
      if (path.endsWith('/assistant-runs')) { draft = { id: 'd-1', version: 1, status: 'EDITABLE', items: [property], introduction: 'Căn hộ phù hợp nhất trong giỏ hàng kiểm định.' }; return route.fulfill({ json: { draft_id: 'd-1', items_count: 1 } }); }
      if (path.endsWith('/manual-candidates')) return route.fulfill({ json: { properties: [{ ...property, id: property.unit_id, version: 1 }] } });
      if (path.endsWith('/approve-send')) { publication = { id: 'pub-audit' }; draft.status = 'SENT'; return route.fulfill({ json: { publication_id: 'pub-audit' } }); }
      if (path.endsWith('/share')) { linkExpiry = body.expires_at; return route.fulfill({ json: { token: 'token-audit-valid', agency_slug: 'audit-agency', host: null, expires_at: linkExpiry } }); }
      return ancillaryOrFail(route);
    });

    await page.goto('/staff/chat');
    await page.getByText('Yêu cầu tư vấn kiểm định', { exact: true }).click();

    const panel = page.getByRole('region', { name: 'Chuẩn bị và duyệt tư vấn' });
    await expect(panel.getByRole('heading', { name: 'Hồ sơ tư vấn' })).toBeVisible();

    await panel.getByLabel('Ngân sách (VNĐ)', { exact: true }).fill('3500000000');
    await panel.getByLabel('Phòng ngủ tối thiểu').fill('2');
    await panel.getByLabel('Ngân sách bao gồm').selectOption('PROPERTY_PRICE');
    await panel.getByLabel('Giới hạn ngân sách').selectOption('FIRM');
    await panel.getByRole('button', { name: 'Đề xuất nhu cầu để khách xác nhận' }).click();

    await panel.getByText('Ghi nhận khách đã đồng ý qua kênh bên ngoài', { exact: true }).click();
    const localTime = offset => { const d = new Date(Date.now() + offset); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0,16); };
    await panel.getByLabel('Thời gian khách đồng ý').fill(localTime(-60000));
    await panel.getByLabel('Nội dung đã thống nhất').fill('Khách hàng đã gọi điện xác nhận ngân sách 3.5 tỷ và 2 phòng ngủ.');
    await panel.getByRole('button', { name: 'Ghi nhận khách đã đồng ý', exact: true }).click();

    await panel.getByRole('button', { name: 'Tìm căn theo nhu cầu đã xác nhận' }).click();
    await expect(panel.getByText(property.title, { exact: true })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-sale-draft-ready.png'), fullPage: true });

    await panel.getByRole('button', { name: 'Duyệt và đăng vào hội thoại' }).click();
    await expect(panel.getByText('Đã duyệt · Chờ chia sẻ', { exact: true })).toBeVisible();

    await panel.getByLabel('Thời điểm liên kết hết hạn').fill(localTime(86400000));
    await panel.getByRole('button', { name: 'Tạo hoặc cấp lại liên kết riêng' }).click();
    await expect(panel.getByLabel('Liên kết riêng', { exact: true })).toHaveValue(/\/result\?agency=audit-agency#token=token-audit-valid/);
    await page.screenshot({ path: testInfo.outputPath('audit-sale-shared-link.png'), fullPage: true });
  });

  test('TC-RESULT-01: [Happy Path & Auth] Khách xem đề xuất riêng tư và gửi yêu cầu gọi lại', async ({ page }, testInfo) => {
    let callbackSubmitted = null;
    const property = { unit_id: 'u-1', title: 'Căn hộ Masteri Centre Point', price: 3200000000, bedrooms: 2, area: 72, district: 'Thủ Đức', evidence: { matched_reasons: ['Đúng khoảng ngân sách 3.5 tỷ', 'Đủ 2 phòng ngủ'], trade_offs: ['Tầng 12 chưa đạt ưu tiên tầng cao từ 15'], unverified_aspects: ['Phí quản lý hàng tháng'] } };

    await page.route('**/api/hm/**', async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path.endsWith('/result')) {
        return route.fulfill({ json: {
          publication_id: 'pub-audit',
          state: 'RELEASED',
          introduction: 'Danh sách căn hộ đã được kiểm duyệt bởi chuyên viên tư vấn.',
          items: [property],
          criteria: { budget: 3500000000, bedrooms: 2 },
          reviewer_name: 'Chuyên viên kiểm định',
          outdated_reasons: []
        }});
      }
      if (path.endsWith('/feedback')) {
        callbackSubmitted = req.postDataJSON();
        expect(req.headers().authorization).toBe('Bearer token-audit-valid');
        return route.fulfill({ json: { status: 'RECORDED', id: 'fb-1' } });
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/result?agency=audit-agency#token=token-audit-valid');
    await expect(page.getByRole('heading', { name: 'Kết quả tư vấn đã được kiểm tra', exact: true })).toBeVisible();
    await expect(page.getByText('Căn hộ Masteri Centre Point', { exact: true })).toBeVisible();

    await page.getByRole('button', { name: /^Loại phản hồi:/ }).click();
    await page.getByRole('option', { name: /Tôi muốn chuyên viên gọi lại/ }).click();
    await page.getByLabel('Số điện thoại nhận tư vấn').fill('0901234567');
    await page.getByRole('checkbox', { name: /Tôi đồng ý nhận cuộc gọi tư vấn/ }).check();
    await page.getByRole('button', { name: 'Gửi phản hồi', exact: true }).click();

    await expect(page.getByText(/Đã gửi tới chuyên viên/)).toBeVisible();
    expect(callbackSubmitted.phone).toBe('0901234567');
    expect(callbackSubmitted).toMatchObject({kind:'CALLBACK',consent:true});
    expect(callbackSubmitted.idempotency_key).toBeTruthy();
    await page.screenshot({ path: testInfo.outputPath('audit-buyer-result-feedback.png'), fullPage: true });
  });

  test('TC-RESULT-02: [UI fixture] Render cảnh báo bản tư vấn cần kiểm tra lại', async ({ page }, testInfo) => {
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/result')) {
        return route.fulfill({ json: {
          publication_id: 'pub-outdated',
          outdated_reason: 'Căn hộ trong kho đã thay đổi giá bán từ 3.2 tỷ lên 3.5 tỷ; cần chuyên viên kiểm tra lại.',
          introduction: 'Kho nhà đã thay đổi.',
          criteria: { budget: 3500000000, bedrooms: 2 },
          reviewer_name: 'Chuyên viên kiểm định',
          items: []
        }});
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/result?agency=audit-agency#token=token-outdated');
    await expect(page.getByRole('heading', { name: 'Bản tư vấn cần kiểm tra lại', exact: true })).toBeVisible();
    await expect(page.locator('.result-outdated[role="alert"]')).toContainText('đã thay đổi giá bán');
    await page.screenshot({ path: testInfo.outputPath('audit-result-outdated.png'), fullPage: true });
  });

  test('TC-PAY-01: [Happy Path & Pricing] Chọn gói giải pháp và thanh toán giả lập VNPay', async ({ page }, testInfo) => {
    let orderRow = null;
    const mockOrder = {
      id: 'ord-audit-1', name: 'Pro', amount_vnd: 5000000, status: 'PENDING',
      attempts: [{ id: 'att-1', status: 'PENDING', expires_at: Math.floor(Date.now() / 1000) + 900 }],
      receipt: null, activation: null
    };

    await page.route(url => url.pathname.includes('/api/payment-demo'), async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace('/api/payment-demo', '');
      if (path === '' || path === '/') {
        return route.fulfill({ json: { plans, orders: orderRow ? [orderRow] : [] } });
      }
      if (path === '/orders' && req.method() === 'POST') {
        const body = req.postDataJSON();
        const p = plans.find(x => x.id === body.plan_id) || plans[0];
        orderRow = { ...mockOrder, name: p.name, amount_vnd: p.first_price_vnd };
        return route.fulfill({ json: orderRow });
      }
      if (path.includes('/checkout')) {
        return route.fulfill({ json: { ...orderRow, status: 'PENDING' } });
      }
      if (path.includes('/result')) {
        const body = req.postDataJSON();
        orderRow = { ...orderRow, status: body.outcome, attempts: [{ id: 'att-1', status: body.outcome }], receipt: { id: 'rcpt-1', paid_at: Math.floor(Date.now() / 1000) } };
        return route.fulfill({ json: orderRow });
      }
      if (path.includes('/activate')) {
        orderRow = { ...orderRow, activation: { starts_at: Math.floor(Date.now() / 1000), ends_at: Math.floor(Date.now() / 1000) + 2592000, actions: 5000 } };
        return route.fulfill({ json: orderRow });
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/pricing');
    for (const plan of plans) {
      await expect(page.getByRole('heading', { name: plan.name, exact: true })).toBeVisible();
    }
    await page.screenshot({ path: testInfo.outputPath('audit-pricing-plans.png'), fullPage: true });

    await page.goto('/demo/payment?plan=pro-v1-2026-10-08');
    await expect(page.getByRole('radio', { name: 'Chọn Pro' })).toBeChecked();
    await page.getByRole('button', { name: 'Tạo đơn và tiếp tục' }).click();

    await expect(page.locator('.payment-details')).toContainText('Pro');
    await page.getByRole('button', { name: 'Thanh toán qua VNPay mô phỏng' }).click();
    await page.getByRole('button', { name: 'Mô phỏng thành công' }).click();
    await expect(page.getByRole('heading', { name: 'Thanh toán thành công', exact: true })).toBeVisible();

    await page.getByRole('button', { name: 'Kích hoạt dịch vụ demo' }).click();
    await expect(page.getByRole('heading', { name: 'Dịch vụ demo đã kích hoạt' })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-payment-success.png'), fullPage: true });
  });

  test('TC-PAY-02: [Negative & Recovery] Mô phỏng thất bại thanh toán và thử lại thành công', async ({ page }, testInfo) => {
    let orderRow = null;
    await page.route(url => url.pathname.includes('/api/payment-demo'), async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace('/api/payment-demo', '');
      if (path === '' || path === '/') {
        return route.fulfill({ json: { plans, orders: orderRow ? [orderRow] : [] } });
      }
      if (path === '/orders' && req.method() === 'POST') {
        const body = req.postDataJSON();
        const p = plans.find(x => x.id === body.plan_id) || plans[0];
        orderRow = { id: 'ord-audit-2', name: p.name, amount_vnd: p.first_price_vnd, status: 'PENDING', attempts: [], receipt: null, activation: null };
        return route.fulfill({ json: orderRow });
      }
      if (path.includes('/checkout')) {
        expect(orderRow.status).not.toBe('PAID');
        orderRow.attempts.push({id:'att-' + (orderRow.attempts.length + 1),status:'PENDING',expires_at:Math.floor(Date.now()/1000)+900});
        orderRow.status = 'PENDING';
        return route.fulfill({ json: orderRow });
      }
      if (path.includes('/result')) {
        const body = req.postDataJSON();
        expect(body.attempt_id).toBe(orderRow.attempts.at(-1).id);
        expect(orderRow.attempts.at(-1).status).toBe('PENDING');
        orderRow.attempts.at(-1).status = body.outcome;
        orderRow.status = body.outcome;
        orderRow.receipt = body.outcome === 'PAID' ? { id: 'rcpt-2', paid_at: Math.floor(Date.now() / 1000) } : null;
        return route.fulfill({ json: orderRow });
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/demo/payment?plan=starter-v1-2026-10-08');
    await expect(page.getByRole('radio', { name: 'Chọn Starter' })).toBeChecked();
    await page.getByRole('button', { name: 'Tạo đơn và tiếp tục' }).click();
    await page.getByRole('button', { name: 'Thanh toán qua VNPay mô phỏng' }).click();

    await page.getByRole('button', { name: 'Mô phỏng thất bại' }).click();
    await expect(page.getByRole('heading', { name: 'Thanh toán thất bại', exact: true })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-payment-failure.png'), fullPage: true });

    await page.getByRole('button', { name: 'Thử thanh toán lại' }).click();
    await page.getByRole('button', { name: 'Mô phỏng thành công' }).click();
    await expect(page.getByRole('heading', { name: 'Thanh toán thành công', exact: true })).toBeVisible();
    expect(orderRow.id).toBe('ord-audit-2');
    expect(orderRow.attempts.map(a=>a.status)).toEqual(['FAILED','PAID']);
    expect(orderRow.attempts[0].id).not.toBe(orderRow.attempts[1].id);
    expect(orderRow.receipt.id).toBe('rcpt-2');
  });

  test('TC-AUTH-01: [Happy Path & Auth] Đăng nhập nhân viên thành công và chuyển hướng', async ({ page }, testInfo) => {
    let authUser = null;
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      const method = route.request().method();
      if (path === '/auth/me') {
        if (!authUser) return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
        return route.fulfill({ json: authUser });
      }
      if (path === '/auth/login' && method === 'POST') {
        const body = route.request().postDataJSON();
        if (body.username === 'sale@homematch.vn' && body.password === 'MatKhauDung123!') {
          authUser = {
            id: 'u-sale-1', username: 'sale@homematch.vn', role: 'SALE',
            tenant_mode: true, membership_id: 'mem-1', membership_role: 'SALE',
            sales_capability: true, permissions: { sales: true }, memberships: []
          };
          return route.fulfill({ json: authUser });
        }
        return route.fulfill({ status: 401, json: { detail: 'Sai thông tin đăng nhập.' } });
      }
      if (path === '/sale/conversations') return route.fulfill({ json: { conversations: [], total: 0 } });
      if (path === '/sale/conversations/unread') return route.fulfill({ json: { conversations: 0, messages: 0 } });
      if (path === '/sale/consultation-workflow') return route.fulfill({ json: { enabled: true } });
      if (path === '/sale-ai/availability') return route.fulfill({ json: { mode: 'OFF', available: false } });
      return ancillaryOrFail(route);
    });

    await page.goto('/staff/login');
    await expect(page.getByRole('heading', { name: 'Cổng thông tin nội bộ' })).toBeVisible();

    await page.getByLabel('Email hoặc tên đăng nhập').fill('sale@homematch.vn');
    await page.getByLabel('Mật khẩu', { exact: true }).fill('MatKhauDung123!');
    await page.getByRole('button', { name: 'Đăng nhập' }).click();

    await expect(page).toHaveURL(/\/staff\/chat/);
    await page.screenshot({ path: testInfo.outputPath('audit-auth-success.png'), fullPage: true });
  });

  test('TC-AUTH-02: [Negative & Security] Từ chối đăng nhập sai mật khẩu và bảo vệ an toàn phiên', async ({ page }, testInfo) => {
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      const method = route.request().method();
      if (path === '/auth/me') return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
      if (path === '/auth/login' && method === 'POST') {
        return route.fulfill({ status: 401, json: { detail: 'Tài khoản hoặc mật khẩu không chính xác.' } });
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/staff/login');
    await page.getByLabel('Email hoặc tên đăng nhập').fill('sale@homematch.vn');
    await page.getByLabel('Mật khẩu', { exact: true }).fill('MatKhauSai999!');
    await page.getByRole('button', { name: 'Đăng nhập' }).click();

    await expect(page.locator('.staff-alert-error[role="alert"]')).toContainText('Tài khoản hoặc mật khẩu không chính xác.');
    await page.screenshot({ path: testInfo.outputPath('audit-auth-failure.png'), fullPage: true });
  });

  test('TC-AUTH-03: [UI fixture] Chỉ dẫn trang chọn đại lý', async ({ page }, testInfo) => {
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      if (path === '/auth/me') {
        return route.fulfill({ json: {
          id: 'u-admin-1', username: 'admin@homematch.vn', role: 'ADMIN',
          tenant_mode: true, membership_id: null, membership_role: null,
          sales_capability: false, permissions: {}, memberships: [
            { id: 'm-1', agency_id: 'agency-a', agency_name: 'Đại lý Sài Gòn', role: 'SALE' },
            { id: 'm-2', agency_id: 'agency-b', agency_name: 'Đại lý Hà Nội', role: 'ADMIN' }
          ]
        }});
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/workspace/select');
    await expect(page.getByRole('heading', { name: 'Chọn đại lý' })).toBeVisible();
    await expect(page.getByText('Chọn đại lý hiện hành ở thanh điều hướng để tiếp tục')).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-workspace-select.png'), fullPage: true });
  });

  test('TC-FEED-03: [Negative & Consent] Vô hiệu hóa nút gửi yêu cầu gọi lại khi chưa đồng thuận', async ({ page }, testInfo) => {
    const property = { unit_id: 'u-1', title: 'Căn hộ Masteri Centre Point', price: 3200000000, bedrooms: 2, area: 72, district: 'Thủ Đức', evidence: {} };
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/result')) {
        return route.fulfill({ json: {
          publication_id: 'pub-audit',
          state: 'RELEASED',
          introduction: 'Danh sách căn hộ đã được kiểm duyệt.',
          items: [property],
          criteria: { budget: 3500000000, bedrooms: 2 },
          reviewer_name: 'Chuyên viên kiểm định',
          outdated_reasons: []
        }});
      }
      return ancillaryOrFail(route);
    });

    await page.goto('/result?agency=audit-agency#token=token-audit-valid');
    await page.getByRole('button', { name: /^Loại phản hồi:/ }).click();
    await page.getByRole('option', { name: /Tôi muốn chuyên viên gọi lại/ }).click();
    await page.getByLabel('Số điện thoại nhận tư vấn').fill('0901234567');

    const submitBtn = page.getByRole('button', { name: 'Gửi phản hồi', exact: true });
    await expect(submitBtn).toBeDisabled();
    await page.screenshot({ path: testInfo.outputPath('audit-feedback-no-consent.png'), fullPage: true });

    await page.getByRole('checkbox', { name: /Tôi đồng ý nhận cuộc gọi tư vấn/ }).check();
    await expect(submitBtn).toBeEnabled();
  });

  test('TC-PUB-01: [Navigation & Responsive] Khám phá trang tài liệu và chuyển hướng đường dẫn', async ({ page }, testInfo) => {
    await page.route('**/api/hm/**', async route => {
      const path = new URL(route.request().url()).pathname.replace('/api/hm', '');
      if (path === '/auth/me') return route.fulfill({ status: 401, json: { detail: 'Anonymous' } });
      return ancillaryOrFail(route);
    });

    const article = await page.goto('/docs/bat-dau');
    expect(article.status()).toBe(200);
    await expect(page.locator('main')).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('audit-docs-overview.png'), fullPage: true });

    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto('/about');
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
    await page.screenshot({ path: testInfo.outputPath('audit-about-mobile.png'), fullPage: true });
  });

});
