import { test, expect } from '@playwright/test';

const profile = { budget: 3000000000, bedrooms: 2, min_area: 70, min_floor: 0, max_floor: 15,
  balcony: 'SE', project_ids: ['DEMO'], must_amenities: ['school'], preferences: ['park'],
  unknown: ['Thời điểm chuyển vào'], unresolved_hard: ['Khoảng cách đến nơi làm việc'],
  loan_requested: true, cash: 1000000000, annual_rate_pct: 8, months: 240 };
const proposal = (id, version) => ({ id, seq: version, sender_role: 'SALE', kind: 'CRITERIA_PROPOSAL',
  payload: { proposal_id: id, version, profile, status: 'PENDING' } });

for (const width of [1440,375]) for (const prefix of ['', '/agencies/team1']) test(`closed chat offers a new conversation ${prefix || 'default'} at ${width}px`, async ({page},testInfo) => {
  const state=await fixture(page,{closed:true,messages:[{id:'history',sender_role:'CUSTOMER',kind:'TEXT',text:'Lịch sử cuộc trò chuyện cũ'}],failNewChat:true});
  await page.setViewportSize({width,height:950});
  await page.goto(`${prefix}/chat`);
  const notice=page.getByRole('region',{name:'Cuộc trò chuyện đã đóng'});
  await expect(notice).toBeVisible();
  await expect(page.getByText('Lịch sử cuộc trò chuyện cũ')).toBeVisible();
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Yêu cầu gọi lại',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Tư vấn AI',exact:true})).toBeDisabled();
  await page.screenshot({path:testInfo.outputPath('closed-chat.png'),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  const start=notice.getByRole('button',{name:'Bắt đầu cuộc trò chuyện mới'});
  await start.click();
  await expect(notice.getByRole('alert')).toContainText('Chưa thể tạo chat. Thử lại.');
  await expect(page.getByText('Lịch sử cuộc trò chuyện cũ')).toBeVisible();
  await start.click();
  const composer=page.getByLabel('Nội dung trao đổi cùng chuyên viên');
  await expect(composer).toBeVisible();
  await expect(notice).toHaveCount(0);
  await composer.fill('Tôi muốn tư vấn nhu cầu mới');
  await composer.press('Enter');
  await expect(page.getByText('Tôi muốn tư vấn nhu cầu mới',{exact:true})).toBeVisible();
  expect(state.writes.some(write=>write.path==='/conversations/buyer/messages')).toBe(false);
  expect(state.writes.some(write=>write.path==='/conversations/buyer-new/messages')).toBe(true);
});

test('live close uses event state even when metadata read is stale and retains draft',async({page})=>{
  await fixture(page);
  await page.goto('/chat');
  await page.getByLabel('Nội dung trao đổi cùng chuyên viên').fill('Nhu cầu chưa gửi');
  await expect.poll(()=>page.evaluate(()=>Boolean(window.buyerTestStream?.listeners['conversation.updated']))).toBe(true);
  await page.evaluate(()=>window.buyerTestStream.listeners['conversation.updated']({data:JSON.stringify({id:'buyer',status:'CLOSED',version:2})}));
  const notice=page.getByRole('region',{name:'Cuộc trò chuyện đã đóng'});
  await expect(notice).toBeVisible();
  await expect(notice).toContainText('Nội dung chưa gửi sẽ được giữ');
  await notice.getByRole('button',{name:'Bắt đầu cuộc trò chuyện mới'}).click();
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toHaveValue('Nhu cầu chưa gửi');
});

test('closing during send restores draft and replaces error/retry with closed notice',async({page})=>{
  await fixture(page,{closeOnSend:true});
  await page.goto('/chat');
  const composer=page.getByLabel('Nội dung trao đổi cùng chuyên viên');
  await composer.fill('Tin nhắn khi chuyên viên đóng chat');
  await composer.press('Enter');
  const notice=page.getByRole('region',{name:'Cuộc trò chuyện đã đóng'});
  await expect(notice).toBeVisible();
  await expect(page.getByRole('button',{name:'Thử gửi lại',exact:true})).toHaveCount(0);
  await expect(page.getByText('Chưa thể gửi tin nhắn. Nội dung đã được lưu lại để bạn thử gửi lại.',{exact:true})).toHaveCount(0);
  await notice.getByRole('button',{name:'Bắt đầu cuộc trò chuyện mới'}).click();
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toHaveValue('Tin nhắn khi chuyên viên đóng chat');
});

async function fixture(page, { messages = [], failedSession = false, failSend = false, commitBeforeFailure = false, resultData, waitForResult = false, failReadsAfterConfirm = false, assistantEnabled = true, specialistClaimed = false, oldHandoff = false, closed = false, closeOnSend = false, failNewChat = false } = {}) {
  const state = { messages: [...messages], writes: [], reads: 0, settingsReads: 0, specialistClaimed, handoff: oldHandoff, closed, newChat:false };
  await page.addInitScript(() => {
    window.EventSource = class {
      constructor() { this.listeners = {}; window.buyerTestStream = this; setTimeout(() => this.onopen?.(), 0); }
      addEventListener(name, handler) { this.listeners[name] = handler; }
      close() {}
    };
  });
  await page.route('**/api/hm/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname.replace('/api/hm', '').replace(/^\/agencies\/[^/]+/, '');
    let data = {}, status = 200;
    if (request.method() === 'POST') state.writes.push({ path, body: request.postDataJSON() });
    if (path === '/auth/me') { status = 401; data = { detail: 'Anonymous' }; }
    else if (path === '/customer/session') {
      status = failedSession ? 503 : 201;
      data = failedSession ? { detail: 'Unavailable' } : { conversation_id: 'buyer', session_id: 'guest' };
    } else if (path === '/customer/session/new') {
      if (failNewChat) { failNewChat=false; return route.fulfill({status:503,json:{detail:'Chưa thể tạo chat. Thử lại.'}}); }
      state.newChat=true;data={conversation_id:'buyer-new',session_id:'guest-new'};
    } else if (path === '/conversations/buyer-new') data={id:'buyer-new',status:'OPEN',version:1};
    else if (path === '/conversations/buyer-new/messages') {
      data=request.method()==='GET'?{messages:[]}:{...request.postDataJSON(),id:'new-message',sender_role:'CUSTOMER',kind:'TEXT'};
    } else if (path === '/customer/assistant-settings') { state.settingsReads++; data = { enabled: assistantEnabled && !state.specialistClaimed, handoff: Boolean(state.specialistClaimed) }; }
    else if (path === '/customer/assistant-handoff') { state.handoff = true; data = { responder_mode: 'HUMAN' }; }
    else if (path === '/customer/assistant') { state.aiStarted = true; state.messages.push({ id: 'ai-question', seq: state.messages.length + 1, sender_role: 'CUSTOMER', kind: 'TEXT', text: request.postDataJSON().messages.at(-1).text }); data = { id: 'accepted-turn', state: 'RESERVED' }; }
    else if (path === '/customer/assistant/accepted-turn') {
      if (state.aiFinished) { data = { id: 'accepted-turn', state: 'COMMITTED', reply: 'Căn hộ phù hợp với nhu cầu của bạn.' };
        if (!state.messages.some(m => m.id === 'ai-reply')) state.messages.push({ id: 'ai-reply', seq: state.messages.length + 1, sender_role: 'ASSISTANT', kind: 'TEXT', text: data.reply });
      } else data = { id: 'accepted-turn', state: 'RESERVED' };
    }
    else if (path === '/conversations/buyer') data = { id: 'buyer', status:state.closed?'CLOSED':'OPEN',version:state.closed?2:1, assigned_sale_id: 'specialist', assigned_sale_name: 'Chuyên viên Nguyễn Thị Minh Anh tư vấn căn hộ gia đình' };
    else if (path === '/conversations/buyer/messages') {
      if (request.method() === 'GET') {
        state.reads++;
        if (failReadsAfterConfirm && state.confirmed) return route.fulfill({ status: 503, json: { detail: 'Timeline unavailable' } });
        data = { messages: state.messages };
      }
      else {
        if (closeOnSend) { state.closed=true;return route.fulfill({status:409,json:{detail:'Cuộc hội thoại đã đóng, không thể gửi tin nhắn mới.'}}); }
        const body = request.postDataJSON();
        data = state.messages.find(message => message.client_message_id === body.client_message_id);
        if (!data) {
          data = { ...body, id: `message-${state.messages.length + 1}`, seq: state.messages.length + 1, sender_role: 'CUSTOMER', kind: 'TEXT' };
          if (failSend) { failSend = false; if (commitBeforeFailure) state.messages.push(data); return route.abort('failed'); }
          state.messages.push(data);
        }
      }
    } else if (path === '/conversations/buyer/criteria/confirm') {
      const body = request.postDataJSON();
      data = { id: 'confirmed', seq: state.messages.length + 1, sender_role: 'CUSTOMER', kind: 'CRITERIA_CONFIRMED', payload: { proposal_id: body.proposal_id, profile } };
      state.messages.push(data);
      state.confirmed = true;
    } else if (path === '/conversations/buyer/callback') data = { ok: true };
    else if (path === '/capabilities') data = { agency: { slug: 'team1', name: 'Đại lý minh họa' } };
    else if (path === '/catalog/projects') data = { projects: [{ id: 'DEMO', name: 'Dự án minh họa' }] };
    else if (path === '/catalog/filters') data = { districts: [] };
    else if (path === '/catalog/properties') data = { items: [], total: 0 };
    else if (path === '/result') {
      if (waitForResult) await new Promise(resolve => { state.releaseResult = resolve; });
      if (resultData) data = resultData;
      else { status = 404; data = { detail: 'Kết quả không khả dụng hoặc cần được kiểm tra lại.' }; }
    }
    await route.fulfill({ status, json: data });
  });
  return state;
}

test('promotional homepage and buyer chat omit the consultation strip', async ({ page }, testInfo) => {
  const state = await fixture(page);
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Từ hội thoại với khách');
  await expect(page.getByRole('list', { name: 'Quy trình tư vấn tìm nhà' })).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('buyer-entry.png'), fullPage: true });
  await page.locator('.hm-header-actions').getByRole('link', { name: 'Chat chuyên viên', exact: true }).click();
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toBeVisible();
  await expect(page.getByRole('list', { name: 'Quy trình tư vấn tìm nhà' })).toHaveCount(0);
  await expect(page.locator('.buyer-chat-actions').getByRole('link', { name: 'Xem căn hộ', exact: true })).toHaveCount(0);
  await expect(page.getByText('Sắp ra mắt', { exact: false })).toHaveCount(0);
  expect(state.writes.some(write => /analyses|sale-ai/.test(write.path))).toBe(false);
});

for (const width of [1440, 375]) for (const prefix of ['', '/agencies/team1']) test(`homepage navigation and direct AI view switching ${prefix || 'default'} at ${width}px`, async ({ page }, testInfo) => {
  const state = await fixture(page);
  await page.setViewportSize({ width, height: 900 });
  await page.goto(prefix || '/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Từ hội thoại với khách');
  await expect(page.locator('.hm-header-actions').getByRole('link', { name: 'Chat chuyên viên', exact: true })).toHaveAttribute('href', `${prefix}/chat`);
  await page.screenshot({ path: testInfo.outputPath('homepage-ai.png'), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.goto(`${prefix}/chat?mode=ai`);
  await expect(page).toHaveURL(new RegExp(`${prefix}/chat\\?mode=ai$`));
  await expect(page.getByPlaceholder('Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch...')).toBeVisible();
  for (let i = 0; i < 2; i++) {
    await page.getByRole('button', { name: 'Chat với chuyên viên', exact: true }).click();
    await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Tư vấn AI', exact: true })).toBeEnabled();
    await page.getByRole('button', { name: 'Tư vấn AI', exact: true }).click();
    await expect(page.getByPlaceholder('Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch...')).toBeVisible();
  }
  const settingsReads = state.settingsReads;
  await expect.poll(() => state.settingsReads, { timeout: 8000 }).toBeGreaterThan(settingsReads);
  await expect(page.getByRole('button', { name: 'Chat với chuyên viên', exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('buyer-ai.png'), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  expect(state.writes.filter(write => write.path === '/customer/assistant-handoff')).toHaveLength(0);
  expect(state.writes.filter(write => write.path === '/customer/session')).toHaveLength(1);
});

test('direct AI entry falls back to the specialist when AI is unavailable', async ({ page }) => {
  await fixture(page, { assistantEnabled: false });
  await page.goto('/chat?mode=ai');
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Tư vấn AI', exact: true })).toBeDisabled();
  await expect(page.getByText('Tư vấn AI hiện chưa khả dụng. Bạn có thể trao đổi với chuyên viên.', { exact: true })).toBeVisible();
});

test('explicit handoff leaves AI available until a specialist takes the conversation', async ({ page }) => {
  const state = await fixture(page, { messages: [{ id: 'first', sender_role: 'CUSTOMER', kind: 'TEXT', text: 'Cần căn hộ hai phòng ngủ.' }] });
  await page.goto('/chat?mode=ai');
  await page.locator('.context-bar').getByRole('button', { name: 'Gửi cho chuyên viên', exact: true }).click();
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Tư vấn AI', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Tư vấn AI', exact: true }).click();
  await expect(page.getByPlaceholder('Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch...')).toBeVisible();
  state.specialistClaimed = true;
  await expect(page.getByRole('button', { name: 'Tư vấn AI', exact: true })).toBeDisabled({ timeout: 8000 });
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toBeVisible();
  expect(state.writes.filter(write => write.path === '/customer/assistant-handoff')).toHaveLength(1);
});

for (const width of [1440, 375]) test(`homepage chat navigation sends once in the same conversation at ${width}px`, async ({ page }, testInfo) => {
  const state = await fixture(page);
  await page.setViewportSize({ width, height: 900 });
  await page.goto('/');
  await page.locator('.hm-header-actions').getByRole('link', { name: 'Chat chuyên viên', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Gửi', exact: true })).toBeDisabled();
  await page.getByLabel('Nội dung trao đổi cùng chuyên viên').fill('Mình cần căn 2 phòng ngủ ở Thủ Đức, khoảng 3 tỷ.');
  await page.screenshot({ path: testInfo.outputPath(`light-home-${width}.png`), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.locator('form.chat-composer').evaluate(form => {
    for (let i=0;i<10;i++) form.dispatchEvent(new Event('submit', { bubbles:true,cancelable:true }));
  });
  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.locator('.chat-messages')).toContainText('Mình cần căn 2 phòng ngủ');
  expect(state.writes.filter(write => write.path === '/customer/session')).toHaveLength(1);
  expect(state.writes.filter(write => write.path.endsWith('/messages'))).toHaveLength(1);
});

test('chat entered from the homepage retries an uncertain message with its original identity', async ({ page }) => {
  const state = await fixture(page, { failSend: true, commitBeforeFailure: true });
  await page.goto('/');
  await page.locator('.hm-header-actions').getByRole('link', { name: 'Chat chuyên viên', exact: true }).click();
  const composer = page.getByLabel('Nội dung trao đổi cùng chuyên viên');
  await composer.fill('Gia đình mình cần căn 3 phòng ngủ.');
  await page.getByRole('button', { name: 'Gửi', exact: true }).click();
  await expect(page.getByText('Chưa xác nhận gửi thành công', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Thử gửi lại', exact: true }).click();
  await expect(page).toHaveURL(/\/chat$/);
  const writes = state.writes.filter(write => write.path.endsWith('/messages'));
  expect(writes).toHaveLength(2);
  expect(writes[0].body.client_message_id).toBe(writes[1].body.client_message_id);
  expect(state.messages).toHaveLength(1);
  expect(state.writes.filter(write => write.path === '/customer/session')).toHaveLength(1);
});

test('all criteria are readable, correction preserves the chat, and only the latest version can be confirmed', async ({ page }) => {
  const state = await fixture(page, { messages: [proposal('old', 1), proposal('current', 2)] });
  await page.goto('/chat');
  const summary = page.getByRole('region', { name: 'Bản tóm tắt nhu cầu' }).last();
  await expect(summary).toContainText('Dự án minh họa');
  for (const text of ['3.000.000.000 VNĐ', '2 phòng ngủ', '70 m²', 'Tầng thấp nhất', 'Đông Nam', 'Trường học', 'Công viên', 'Khoảng cách đến nơi làm việc', 'Thời điểm chuyển vào', '8%/năm', '240 tháng']) await expect(summary).toContainText(text);
  await expect(page.getByRole('button', { name: 'Xác nhận nhu cầu', exact: true })).toHaveCount(1);
  await summary.getByRole('button', { name: 'Sửa nhu cầu', exact: true }).click();
  const composer = page.getByLabel('Nội dung trao đổi cùng chuyên viên', { exact: true });
  await expect(composer).toBeFocused();
  await expect(composer).toHaveValue('Tôi muốn sửa nhu cầu: ');
  await composer.fill('');
  await summary.getByRole('button', { name: 'Xác nhận nhu cầu', exact: true }).click();
  await expect(summary).toContainText('Nhu cầu đã xác nhận');
  expect(state.writes.filter(write => write.path.endsWith('/criteria/confirm')).map(write => write.body.proposal_id)).toEqual(['current']);
});

test('an acknowledged confirmation stays confirmed when refreshing the timeline fails', async ({ page }) => {
  const state = await fixture(page, { messages: [proposal('current', 1)], failReadsAfterConfirm: true });
  await page.goto('/chat');
  await page.getByRole('button', { name: 'Xác nhận nhu cầu', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Bản tóm tắt nhu cầu' })).toContainText('Nhu cầu đã xác nhận');
  await expect(page.getByRole('button', { name: 'Xác nhận nhu cầu', exact: true })).toHaveCount(0);
  await expect(page.getByText('Đã xác nhận nhu cầu, nhưng chưa tải được tin nhắn mới.', { exact: true })).toBeVisible();
  expect(state.writes.filter(write => write.path.endsWith('/criteria/confirm'))).toHaveLength(1);
});

test('failed sends remain visible through refresh and retry the same command once', async ({ page }) => {
  const state = await fixture(page, { failSend: true });
  await page.goto('/chat');
  await page.getByLabel('Nội dung trao đổi cùng chuyên viên').fill('Tôi cần hai phòng ngủ.');
  await page.getByRole('button', { name: 'Gửi', exact: true }).click();
  await expect(page.getByText('Chưa xác nhận gửi thành công', { exact: true })).toBeVisible();
  await expect(page.getByText('✓ Đã gửi', { exact: true })).toHaveCount(0);
  const previousReads = state.reads;
  await page.evaluate(() => window.buyerTestStream.listeners.reset_required({ data: '{}', lastEventId: '' }));
  await expect.poll(() => state.reads).toBeGreaterThan(previousReads);
  await expect(page.getByRole('button', { name: 'Thử gửi lại', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Thử gửi lại', exact: true }).click();
  await expect(page.getByText('✓ Đã gửi', { exact: true })).toBeVisible();
  const writes = state.writes.filter(write => write.path.endsWith('/messages'));
  expect(writes).toHaveLength(2);
  expect(writes[0].body.client_message_id).toBe(writes[1].body.client_message_id);
  expect(state.messages).toHaveLength(1);
});

test('a failed session never claims specialist presence and preserves the unsent draft', async ({ page }) => {
  await fixture(page, { failedSession: true });
  await page.goto('/chat');
  await expect(page.getByRole('button', { name: 'Thử kết nối lại', exact: true })).toBeVisible();
  await expect(page.getByText('Trực tuyến', { exact: true })).toHaveCount(0);
  const composer = page.getByLabel('Nội dung trao đổi cùng chuyên viên');
  await composer.fill('Nhu cầu chưa gửi');
  await page.getByRole('button', { name: 'Gửi', exact: true }).click();
  await expect(composer).toHaveValue('Nhu cầu chưa gửi');
});

for (const width of [375, 1440]) test(`chat controls and keyboard callback fit ${width}px`, async ({ page }, testInfo) => {
  await page.setViewportSize({ width, height: 900 });
  const state = await fixture(page, { messages: [proposal('current', 1)] });
  await page.goto('/chat');
  const callback = page.getByRole('button', { name: 'Yêu cầu gọi lại', exact: true });
  for (const control of [callback, page.getByRole('button', { name: 'Tư vấn AI', exact: true }), page.getByLabel('Nội dung trao đổi cùng chuyên viên'), page.getByRole('button', { name: 'Gửi', exact: true })]) {
    const bounds = await control.boundingBox();
    expect(bounds.x).toBeGreaterThanOrEqual(0);
    expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
  }
  await callback.click();
  const dialog = page.getByRole('dialog', { name: 'Yêu cầu chuyên viên gọi lại' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('Số điện thoại để chuyên viên liên hệ')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();
  await expect(callback).toBeFocused();
  await callback.click();
  await dialog.getByLabel('Số điện thoại để chuyên viên liên hệ').fill('+84 912 345 678');
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: 'Hủy', exact: true })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: 'Gửi yêu cầu', exact: true })).toBeFocused();
  await page.keyboard.press('Tab');
  // Native modal inertness prevents focus reaching the app; browser chrome is allowed.
  await expect(callback).not.toBeFocused();
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).not.toBeFocused();
  await dialog.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
  await expect(dialog).toContainText('Đã ghi nhận yêu cầu gọi lại.');
  await expect(dialog).not.toContainText('5 phút');
  expect(state.writes.find(write => write.path.endsWith('/callback')).body.phone).toBe('+84912345678');
  await dialog.getByRole('button', { name: 'Tiếp tục trao đổi', exact: true }).click();
  await page.screenshot({ path: testInfo.outputPath(`buyer-chat-${width}.png`), fullPage: true });
});

test('result loading and honest no-match are distinct from an approved shortlist', async ({ page }, testInfo) => {
  const state = await fixture(page, { resultData: { criteria: profile, items: [], blockers: [] }, waitForResult: true });
  await page.setViewportSize({ width: 375, height: 900 });
  await page.goto('/result#token=synthetic-no-match');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Đang tải bản tư vấn');
  await expect(page.getByText('Bản tư vấn đã duyệt', { exact: true })).toHaveCount(0);
  await expect.poll(() => typeof state.releaseResult).toBe('function');
  state.releaseResult();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Chưa có căn hộ phù hợp với nhu cầu');
  await expect(page.getByText('Chưa có căn hộ nào phù hợp đầy đủ các tiêu chí đã chọn.', { exact: false })).toBeVisible();
  expect(state.writes.filter(write => /criteria\/(confirm|patch)/.test(write.path))).toEqual([]);
  await expect(page.locator('.criteria-summary')).toContainText('3.000.000.000 VNĐ');
  await page.screenshot({ path: testInfo.outputPath('buyer-result-no-match.png'), fullPage: true });
});

test('result missing, unavailable and recoverable states never claim approval', async ({ page }) => {
  await fixture(page);
  await page.goto('/result');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Mở bản tư vấn bằng liên kết riêng');
  await expect(page.getByRole('link', { name: 'Trở lại cuộc tư vấn', exact: true })).toHaveAttribute('href', '/chat');
  await page.goto('/chat');
  await page.goto('/result#token=synthetic-invalid');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Liên kết tư vấn không còn khả dụng');
  await expect(page.getByRole('button', { name: 'Thử tải lại', exact: true })).toBeVisible();
  await expect(page.getByText('Bản tư vấn đã duyệt', { exact: true })).toHaveCount(0);
});

test('old unassigned handoff remains eligible for AI after reload', async ({ page }) => {
  await fixture(page, { oldHandoff: true });
  await page.goto('/chat?mode=ai');
  await expect(page.getByPlaceholder('Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch...')).toBeVisible();
});

test('specialist claim waits for the accepted AI reply before leaving AI view', async ({ page }) => {
  const state = await fixture(page);
  await page.goto('/chat?mode=ai');
  await page.getByPlaceholder('Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch...').fill('Tìm căn hộ hai phòng ngủ');
  await page.getByRole('button', { name: 'Hỏi AI', exact: true }).click();
  await expect.poll(() => state.aiStarted).toBe(true);
  state.specialistClaimed = true;
  const reads = state.settingsReads;
  await expect.poll(() => state.settingsReads, { timeout: 8000 }).toBeGreaterThan(reads);
  await expect(page.getByText('Trợ lý AI đang tìm kiếm căn hộ phù hợp...', { exact: true })).toBeVisible();
  await expect(page.getByPlaceholder('Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch...')).toBeDisabled();
  state.aiFinished = true;
  await expect(page.getByLabel('Nội dung trao đổi cùng chuyên viên')).toBeVisible({ timeout: 10000 });
  await expect(page.getByRole('button', { name: 'Tư vấn AI', exact: true })).toBeDisabled();
  await page.reload();
  await expect(page.locator('.chat-messages')).toContainText('Căn hộ phù hợp với nhu cầu của bạn.');
  expect(state.writes.filter(write => write.path === '/customer/session')).toHaveLength(2);
});
