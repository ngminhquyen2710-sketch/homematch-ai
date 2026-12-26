import { test, expect } from '@playwright/test';

async function salesChat(page, exhausted=false, mode='LIVE', aiAgreed=false) {
  const requests=[];
  const conversation={id:'synthetic-chat',assigned_sale:'synthetic-sale',status:'OPEN',version:1,ticket_version:1,requirement_version:aiAgreed?1:null,latest_text:'Synthetic buyer request'};
  await page.route('**/api/hm/**', async route => {
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    requests.push(path);
    let data={items:[]};
    if(path==='/auth/me') data={id:'synthetic-sale',username:'sale',role:'SALE',membership_id:'synthetic-membership',membership_role:'SALE',tenant_mode:true,sales_capability:true,permissions:{sales:true,ai_manage:false},memberships:[]};
    else if(path==='/sale/conversations') data={conversations:[conversation],total:1,next_offset:null};
    else if(path==='/conversations/synthetic-chat') data=conversation;
    else if(path==='/conversations/synthetic-chat/messages') data={messages:[{id:'message-1',seq:1,sender_role:'CUSTOMER',kind:'TEXT',text:'Synthetic buyer request'}],next_before_seq:null};
    else if(path==='/catalog/projects') data={projects:[]};
    else if(path==='/sale/consultation-workflow') data={enabled:false};
    else if(path.endsWith('/events')) return route.fulfill({contentType:'text/event-stream',body:': heartbeat\n\n'});
    else if(path==='/sale-ai/availability') data={mode,available:!exhausted && mode!=='OFF',blocking_reason:exhausted?'PROVIDER_BUDGET_UNAVAILABLE':mode==='OFF'?'AGENCY_AI_DISABLED':null};
    else if(path==='/sale-ai/quota') data={remaining:exhausted?0:99};
    else if(path==='/sale-ai/copilot' || path==='/sale-ai/assist') {
      if(exhausted) return route.fulfill({status:403,json:{detail:'PROVIDER_BUDGET_UNAVAILABLE'}});
      data={quota:{remaining:99},advice:{1:{status:'done',mode:'llm',criteria:{budget_max:2000000000,bedrooms_min:2},note:'Synthetic needs summary',suggested_questions:['Anh/chị ưu tiên khu vực nào?'],warnings:[],missing_info:[],ready_to_search:true}}};
    } else if(path==='/sale-ai/find') data={no_match:true,message:'Synthetic search result',recommendations:[],criteria:{budget_max:2000000000,bedrooms_min:2},quota:{remaining:99}};
    await route.fulfill({json:data});
  });
  await page.goto('/staff/chat');
  await page.getByRole('button').filter({hasText:'Synthetic buyer request'}).click();
  return requests;
}

test('tenant sales retain automatic legacy Copilot and find without configuration or billing steps', async ({page}) => {
  const requests=await salesChat(page);
  await expect(page.getByText('Synthetic needs summary')).toBeVisible();
  await expect(page.getByText(/Hạn mức AI còn lại/)).toHaveCount(0);
  await expect(page.locator('a[href="/staff/usage"]')).toHaveCount(0);
  await expect(page.getByText('Phân tích AI có xác nhận')).toHaveCount(0);
  await expect(page.locator('a[href="/workspace/ai"]')).toHaveCount(0);
  await page.getByRole('button',{name:'Tìm căn theo nhu cầu'}).click();
  await expect(page.getByText('Synthetic search result')).toBeVisible();
  expect(requests).toContain('/sale-ai/copilot');
  expect(requests).toContain('/sale-ai/find');
  expect(requests.some(path=>path.includes('analysis-preview') || path==='/workspace/ai-policy')).toBe(false);
});

test('exhaustion informs sales while retaining the chat composer', async ({page}) => {
  await salesChat(page,true);
  await expect(page.getByText(/Hạn mức AI đã hết/)).toBeVisible();
  await expect(page.getByText(/Hạn mức AI còn lại/)).toHaveCount(0);
  const composer=page.getByRole('textbox',{name:'Tin nhắn cho khách hàng'});
  await expect(composer).toBeEnabled();
  await composer.fill('Synthetic manual reply');
  await expect(page.getByRole('button',{name:'Gửi',exact:true})).toBeEnabled();
});

test('manual mode does not analyze until Sale requests assistance', async ({page}) => {
  const requests=await salesChat(page,false,'MANUAL');
  await expect(page.getByRole('button',{name:'Phân tích nhu cầu',exact:true})).toBeVisible();
  await page.waitForTimeout(1200);
  expect(requests).not.toContain('/sale-ai/copilot');
  expect(requests).not.toContain('/sale-ai/assist');
  await page.getByRole('button',{name:'Phân tích nhu cầu',exact:true}).click();
  await expect(page.getByText('Synthetic needs summary')).toBeVisible();
  expect(requests).toContain('/sale-ai/assist');
  await expect(page.getByText(/Hạn mức AI còn lại/)).toHaveCount(0);
});

test('no AI mode preserves manual chat without background requests', async ({page}) => {
  const requests=await salesChat(page,false,'OFF');
  await expect(page.getByText(/Quản trị viên đang tắt hỗ trợ AI/)).toBeVisible();
  await expect(page.getByRole('button',{name:'Tìm căn theo nhu cầu',exact:true})).toBeDisabled();
  await expect(page.getByRole('textbox',{name:'Tin nhắn cho khách hàng'})).toBeEnabled();
  expect(requests).not.toContain('/sale-ai/copilot');
});

test('AI-agreed handoff can send homes without another buyer confirmation', async ({page}) => {
  const requests=await salesChat(page,false,'LIVE',true);
  await page.route('**/api/hm/sale-ai/find',route=>route.fulfill({json:{criteria:{budget_max:4500000000,bedrooms_min:3},requirement_version:1,search_snapshot_id:'ai-agreed',checked_count:1,recommendations:[{apartment:{id:'home',title:'Nhà từ nhu cầu đã xác nhận với AI',price:4400000000,bedrooms:3,area_m2:70}}]}}));
  await page.getByRole('button',{name:'Tìm căn theo nhu cầu',exact:true}).click();
  await expect(page.getByRole('button',{name:'Gửi nhu cầu để khách xác nhận'})).toHaveCount(0);
  const send=page.getByRole('button',{name:/Gửi 1 căn cho khách/});
  await expect(send).toBeEnabled();
  await send.click();
  await expect(page.getByText(/Đã gửi cho khách, khách sẽ thấy ngay/)).toBeVisible();
  expect(requests.some(path=>path.endsWith('/criteria/proposals'))).toBe(false);
});

for (const width of [1440, 375]) test(`Sales handoff supports direct sending, retry and refreshed results at ${width}px`, async ({page}, testInfo) => {
  await page.setViewportSize({width,height:950});
  await page.addInitScript(() => {
    window.testStreams=[];
    window.EventSource=class extends EventTarget {
      constructor(){super();window.testStreams.push(this);}
      close(){window.testStreams=window.testStreams.filter(stream=>stream!==this);}
    };
  });
  await salesChat(page);
  let confirmed=false, searches=0, sends=0;
  const proposals=[];
  await page.route('**/api/hm/conversations/synthetic-chat',route=>route.fulfill({json:{id:'synthetic-chat',assigned_sale:'synthetic-sale',status:'OPEN',version:confirmed?2:1,ticket_version:confirmed?2:1,requirement_version:confirmed?1:null}}));
  await page.route('**/api/hm/sale-ai/find',route=>{
    searches++;
    return route.fulfill({json:{criteria:{budget_max:8000000000,bedrooms_min:3},semantic_query:'gần Bắc Ninh',checked_count:42,search_snapshot_id:`snapshot-${searches}`,recommendations:[{apartment:{id:'home',title:'Nhà thử nghiệm Gia Lâm',price:7800000000,bedrooms:3,area_m2:42,property_type:'HOUSE',storeys:4}}]}});
  });
  const sendRequests=[];
  await page.route('**/api/hm/conversations/synthetic-chat/criteria/proposals',route=>{
    proposals.push(route.request().postDataJSON());
    return route.fulfill({status:500,json:{detail:'Unexpected buyer confirmation request'}});
  });
  await page.route('**/api/hm/conversations/synthetic-chat/send-properties',route=>{
    sends++;
    sendRequests.push(route.request().postDataJSON());
    expect(route.request().postDataJSON().search_snapshot_id).toBe(`snapshot-${searches}`);
    return sends===1 ? route.fulfill({status:503,json:{detail:'Thử lại gửi nhà'}})
      : route.fulfill({status:201,json:{status:'SENT'}});
  });
  if(width===375)await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
  await page.getByRole('button',{name:'Tìm căn theo nhu cầu',exact:true}).click();
  const send=page.getByRole('button',{name:/Gửi 1 căn cho khách/});
  await expect(send).toBeEnabled();
  await expect(page.getByRole('button',{name:'Gửi nhu cầu để khách xác nhận'})).toHaveCount(0);
  await send.click();
  await expect(page.getByText('Thử lại gửi nhà',{exact:true})).toBeVisible();
  await send.click();
  expect(sendRequests[0]).toEqual(sendRequests[1]);
  expect(proposals).toHaveLength(0);
  await expect(page.getByText(/Đã gửi cho khách, khách sẽ thấy ngay/)).toBeVisible();
  await page.screenshot({path:testInfo.outputPath(`direct-send-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  confirmed=true;
  await page.evaluate(()=>window.testStreams.forEach(stream=>stream.dispatchEvent(new MessageEvent('criteria.updated',{data:'{}'}))));
  const refresh=page.getByRole('button',{name:'Tìm lại theo nhu cầu đã xác nhận'});
  await expect(refresh).toBeVisible();
  await expect(send).toBeDisabled();
  await refresh.click();
  await expect(send).toBeEnabled();
  await send.click();
  await expect(page.getByText(/Đã gửi cho khách, khách sẽ thấy ngay/)).toBeVisible();
  expect(sends).toBe(3);
});
