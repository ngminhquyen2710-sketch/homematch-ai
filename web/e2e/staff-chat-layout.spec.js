import { test, expect } from '@playwright/test';

for (const width of [1440, 375]) test(`consultation close explains required note at ${width}px`, async ({page}, testInfo) => {
  await page.setViewportSize({width, height:950});
  await page.addInitScript(() => { window.EventSource=class {addEventListener(){} close(){}}; });
  const meta={id:'consultation-close',assigned_sale:'sale-demo',status:'OPEN',version:1,consultation_workflow:true};
  const posts=[];
  let closed=false;
  await page.route('**/api/hm/**', async route => {
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    let json={items:[],projects:[],available:false,mode:'OFF'};
    if(path==='/auth/me')json={id:'sale-demo',username:'Synthetic Sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,permissions:{sales:true},memberships:[]};
    else if(path==='/sale/conversations')json={conversations:[{...meta,status:closed?'CLOSED':'OPEN',version:closed?2:1}],total:1,next_offset:null};
    else if(path==='/conversations/consultation-close')json={...meta,status:closed?'CLOSED':'OPEN',version:closed?2:1};
    else if(path.endsWith('/messages'))json={messages:[],next_before_seq:null};
    else if(path.endsWith('/close')) {
      posts.push(route.request().postDataJSON());
      closed=true;json={...meta,status:'CLOSED',version:2};
    }
    return route.fulfill({json});
  });
  await page.goto('/staff/chat');
  await page.locator('.sales-inbox-item').click();
  await page.getByRole('button',{name:'Đóng chat',exact:true}).click();
  const note=page.getByRole('textbox',{name:'Ghi chú đóng (bắt buộc)',exact:true});
  const confirm=page.getByRole('button',{name:'Xác nhận đóng',exact:true});
  await expect(note).toHaveAttribute('required','');
  await expect(note).toHaveAccessibleDescription(/Nhập từ 10 đến 1.000 ký tự/);
  await expect(confirm).toBeDisabled();
  await note.fill('Zalo');
  await expect(note).toHaveAttribute('aria-invalid','true');
  await expect(page.getByRole('status').filter({hasText:'Cần thêm 6 ký tự'})).toBeVisible();
  await expect(confirm).toBeDisabled();
  await page.screenshot({path:testInfo.outputPath(`close-note-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await note.fill('   123456789   ');
  await expect(confirm).toBeDisabled();
  await note.fill('          ');
  await expect(confirm).toBeDisabled();
  expect(posts).toHaveLength(0);
  await note.fill('Qua Zalo.');
  await expect(confirm).toBeDisabled();
  await note.fill('Qua Zalo. ');
  await expect(confirm).toBeDisabled();
  await note.fill('Qua Zalo nhé.');
  await expect(note).toHaveAttribute('aria-invalid','false');
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(page.getByText('Đã đóng · Lịch sử trò chuyện được giữ lại.',{exact:true})).toBeVisible();
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({version:1,reason:'MANUAL_CONTINUATION',note:'Qua Zalo nhé.'});
});

async function fixture(page) {
  await page.addInitScript(() => { window.EventSource=class {addEventListener(){}close(){}}; });
  const writes=[];
  await page.route('**/api/hm/**',route=>{
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    if(route.request().method()==='POST')writes.push(path);
    const meta={id:'synthetic-chat',assigned_sale:'sale-demo',status:'OPEN',version:1};
    let json={items:[],projects:[]};
    if(path==='/auth/me')json={id:'sale-demo',username:'Synthetic Sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,permissions:{sales:true},memberships:[]};
    else if(path==='/sale/conversations')json={conversations:[meta],total:1,next_offset:null};
    else if(path==='/conversations/synthetic-chat')json=meta;
    else if(path.endsWith('/messages'))json={messages:[{id:'m1',seq:1,sender_role:'CUSTOMER',kind:'TEXT',text:'Mình cần căn 2 phòng ngủ, khoảng 3 tỷ.'}],next_before_seq:null};
    else if(path==='/sale-ai/quota')json={remaining:8};
    else if(path==='/sale-ai/availability')json={mode:'LIVE',available:true,blocking_reason:null};
    else if(path==='/sale-ai/copilot')json={quota:{remaining:8},advice:{1:{status:'done',mode:'llm',criteria:{budget_max:3000000000,bedrooms_min:2},note:'Khách cần căn 2 phòng ngủ, ngân sách khoảng 3 tỷ.',suggested_questions:['Anh/chị muốn ở khu vực nào?'],ready_to_search:true}}};
    return route.fulfill({json});
  });
  return writes;
}
for(const width of [1440,1100,375])test(`three-pane chat and hideable navigation at ${width}px`,async({page},testInfo)=>{
  const writes=await fixture(page);
  await page.setViewportSize({width,height:900});
  await page.goto('/staff/chat');
  await page.locator('.sales-inbox-item').filter({hasText:'#syntheti'}).click();
  const ai=page.getByRole('region',{name:'Hồ sơ và đề xuất riêng tư'});
  if(width===375)await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
  await expect(page.getByRole('button',{name:'AI Sale',exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Tiêu chí',exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Khớp căn',exact:true})).toHaveCount(0);
  await expect(ai.getByText(/Hạn mức AI còn lại/)).toHaveCount(0);
  await expect(ai.getByRole('button',{name:'Tìm căn theo nhu cầu'})).toBeVisible();
  await expect(ai.getByRole('heading',{name:'Phân tích AI có xác nhận'})).toHaveCount(0);
  await expect(page.getByText('Khách cần căn 2 phòng ngủ, ngân sách khoảng 3 tỷ.')).toBeVisible();
  await expect(ai.getByText('Tiêu chí cần khách xác nhận')).toHaveCount(0);
  await expect(ai.getByText('Đề xuất cần duyệt')).toHaveCount(0);
  if(width===375)await page.getByRole('button',{name:'Trao đổi',exact:true}).click();
  const composer=page.getByLabel('Tin nhắn cho khách hàng');
  await composer.fill('Bản nháp vẫn còn khi ẩn điều hướng');
  if(width>768){
    const boxes=await Promise.all(['.staff-queue-pane','.staff-conversation-pane','.staff-ai-pane'].map(selector=>page.locator(selector).boundingBox()));
    expect(Math.max(...boxes.map(box=>box.y))-Math.min(...boxes.map(box=>box.y))).toBeLessThan(2);
    expect(boxes[2].x).toBeGreaterThan(boxes[1].x+boxes[1].width);
  }
  await page.getByRole('button',{name:'Ẩn điều hướng',exact:true}).click();
  await expect(page.locator('#agency-sidebar')).toBeHidden();
  await expect(composer).toHaveValue('Bản nháp vẫn còn khi ẩn điều hướng');
  await page.getByRole('button',{name:'Hiện điều hướng',exact:true}).click();
  await expect(page.locator('#agency-sidebar')).toBeVisible();
  await page.screenshot({path:testInfo.outputPath(`staff-ai-${width}.png`),fullPage:true});
  expect(writes.filter(path=>path!=='/sale-ai/copilot' && !path.endsWith('/read'))).toEqual([]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  if(width===375)await expect(page.locator('.staff-queue-pane')).toBeHidden();
});

test('hidden sidebar preference survives reload and can be restored with keyboard',async({page})=>{
  await fixture(page);
  await page.goto('/staff/chat');
  await page.getByRole('button',{name:'Ẩn điều hướng',exact:true}).click();
  await page.reload();
  const toggle=page.getByRole('button',{name:'Hiện điều hướng',exact:true});
  await expect(toggle).toHaveAttribute('aria-expanded','false');
  await expect(page.locator('#agency-sidebar')).toBeHidden();
  await toggle.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#agency-sidebar')).toBeVisible();
});

for (const width of [1440, 1100, 375]) test(`readable inbox times and reliable close at ${width}px`, async ({page}, testInfo) => {
  await page.setViewportSize({width, height:950});
  await page.addInitScript(() => { window.EventSource=class {addEventListener(){} close(){}}; });
  const open={id:'reliable-chat',assigned_sale:'sale-demo',status:'OPEN',version:1};
  const posts=[];
  let closed=false;
  await page.route('**/api/hm/**', async route => {
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    let json={items:[],projects:[],available:false,mode:'OFF'};
    if(path==='/auth/me')json={id:'sale-demo',username:'Synthetic Sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,permissions:{sales:true},memberships:[]};
    else if(path==='/sale/conversations')json={conversations:[
      {...open,latest_text:'Một tin nhắn dài để kiểm tra việc xuống dòng và giữ thời gian trong hàng.',latest_time:'2026-10-08T07:06:58Z',unread_count:3},
      {...open,id:'closed-chat',status:'CLOSED',latest_time:'2026-10-07T03:06:58Z'},
    ],total:2,next_offset:null}; // Deliberately stale queue after the acknowledged close.
    else if(path==='/conversations/reliable-chat')json=closed?{...open,status:'CLOSED',version:2}:open;
    else if(path.endsWith('/messages'))json={messages:[{id:'m',seq:1,sender_role:'CUSTOMER',kind:'TEXT',text:'Mình cần tư vấn.'}],next_before_seq:null};
    else if(path.endsWith('/close')) {
      posts.push(route.request().postDataJSON());
      if(posts.length===1)return route.fulfill({status:503,json:{detail:'Mất kết nối. Thử lại.'}});
      closed=true;json={...open,status:'CLOSED',version:2};
    }
    return route.fulfill({json});
  });
  await page.goto('/staff/chat');
  const rows=page.locator('.sales-inbox-item');
  await expect(rows).toHaveCount(2);
  await expect(rows.first().locator('time')).toContainText('14:06:58');
  await expect(rows.first().locator('time')).toContainText(/08[/-]10/);
  expect(await rows.first().locator('time').evaluate(el=>parseFloat(getComputedStyle(el).fontSize))).toBeGreaterThanOrEqual(12);
  expect((await rows.first().boundingBox()).height).toBeLessThan(110);
  await expect(rows.first()).not.toContainText('Khách hàng');
  await expect(rows.first()).not.toContainText('Tin cuối');
  await expect(rows.first().locator('.sales-inbox-status-dot')).toHaveAttribute('aria-label','Đang tư vấn');
  await expect(rows.last().locator('.sales-inbox-status-dot')).toHaveAttribute('aria-label','Đã đóng');
  for (const row of await rows.all()) {
    const overflow=await row.evaluate(el=>{
      const parent=el.getBoundingClientRect();
      return [...el.querySelectorAll('span,time,strong')].some(child=>{
        const box=child.getBoundingClientRect();return box.top<parent.top || box.bottom>parent.bottom+1 || box.right>parent.right+1;
      });
    });
    expect(overflow).toBe(false);
  }
  await page.screenshot({path:testInfo.outputPath(`inbox-timer-${width}.png`),fullPage:true});
  await rows.first().click();
  await page.getByRole('button',{name:'Đóng chat',exact:true}).click();
  await expect(page.getByText('Đóng cuộc trò chuyện này?',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Hủy',exact:true}).click();
  expect(posts).toHaveLength(0);
  await page.getByRole('button',{name:'Đóng chat',exact:true}).click();
  await page.getByRole('button',{name:'Xác nhận đóng',exact:true}).click();
  await expect(page.getByRole('alert').filter({hasText:'Mất kết nối'})).toBeVisible();
  await page.getByRole('button',{name:'Xác nhận đóng',exact:true}).click();
  await expect(page.getByText('Đã đóng · Lịch sử trò chuyện được giữ lại.',{exact:true})).toBeVisible();
  expect(posts).toHaveLength(2);expect(posts[0]).toEqual(posts[1]);
  await expect(page.getByLabel('Tin nhắn cho khách hàng')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Đóng chat',exact:true})).toHaveCount(0);
  if(width===375)await page.getByRole('button',{name:'Danh sách hội thoại',exact:true}).click();
  await expect(rows.first().locator('.sales-inbox-status-dot')).toHaveAttribute('aria-label','Đã đóng');
  await expect.poll(async()=>rows.first().locator('.sales-inbox-status-dot').getAttribute('data-state'),{timeout:7000}).toBe('CLOSED');
  await page.screenshot({path:testInfo.outputPath(`closed-chat-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
});
