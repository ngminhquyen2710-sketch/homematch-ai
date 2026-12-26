import { test, expect } from '@playwright/test';

// Shared synthetic state drives two browser contexts and EventSource replay.
// Actual database authority and SSE transport have separate integration gates.
function fixture() {
  const messages=[],writes=[];
  const unit={id:'P-CLEANUP-01',project_id:'CLEANUP',project_name:'Dự án mô phỏng',
    property_type:'APARTMENT',price:3000000000,bedrooms:2,area:70,floor:5,
    district:'Quận Cầu Giấy',availability:'AVAILABLE',published:true,media:[],
    amenities:[],description:'Căn hộ tổng hợp dùng kiểm tra giao diện.'};
  const conversation={id:'cleanup-conversation',status:'OPEN',version:1,ticket_version:1,
    assigned_sale:'synthetic-sale',assigned_sale_name:'Chuyên viên mô phỏng'};
  async function install(page,staff=false) {
    await page.route('https://fonts.googleapis.com/**',r=>r.fulfill({body:'',contentType:'text/css'}));
    await page.route('https://fonts.gstatic.com/**',r=>r.abort());
    await page.route('**/api/hm/**',async route=>{
      const request=route.request(),url=new URL(request.url()),path=url.pathname.replace('/api/hm','');
      if(['POST','PUT','PATCH','DELETE'].includes(request.method())) writes.push({path,body:request.postDataJSON()});
      let status=200,data={};
      if(path==='/auth/me') {
        status=staff?200:401;
        data=staff?{id:'synthetic-sale',username:'synthetic-sale',role:'SALE',membership_id:'synthetic-membership'}:{detail:'Anonymous'};
      } else if(path==='/catalog/projects') data={projects:[{id:'CLEANUP',name:unit.project_name,district:unit.district}]};
      else if(path==='/catalog/filters') data={districts:[unit.district]};
      else if(path==='/catalog/properties') data={items:[unit],properties:[unit],total:1,next_offset:null};
      else if(path==='/catalog/properties/'+unit.id) data=unit;
      else if(path==='/catalog/media') data={items:[]};
      else if(path==='/capabilities') data={customer_ai_enabled:false,consultation_mode:'HUMAN'};
      else if(path==='/customer/session') {status=request.method()==='POST'?201:200;data={session_id:'synthetic-guest',conversation_id:conversation.id};}
      else if(path==='/sale/conversations') data={conversations:[{...conversation,latest_text:messages.at(-1)?.text}],total:1,next_offset:null};
      else if(path==='/conversations/'+conversation.id) data=conversation;
      else if(path.endsWith('/messages')) {
        if(request.method()==='POST') {
          const body=request.postDataJSON();
          data={...body,id:'message-'+(messages.length+1),seq:messages.length+1,sender_role:staff?'SALE':'CUSTOMER',kind:'TEXT',content:body.text,created_at:'2026-10-05T00:00:00Z'};
          messages.push(data);status=201;
        } else data={messages,next_before_seq:null};
      } else if(path.endsWith('/events')) {
        const cursor=Number(url.searchParams.get('last_event_id')||0);
        const body=messages.filter(m=>m.seq>cursor).map(m=>`id: ${m.seq}\nevent: message.created\ndata: ${JSON.stringify(m)}\n\n`).join('') || ': heartbeat\n\n';
        return route.fulfill({contentType:'text/event-stream',body});
      } else if(path==='/analytics/events') data={ok:true};
      else {status=404;data={detail:'Unhandled synthetic route'};}
      await route.fulfill({status,json:data});
    });
  }
  return {install,writes,messages,unit};
}

test('customer filters catalog and opens a property-context consultation',async ({page})=>{
  const state=fixture();await state.install(page);
  await page.goto('/');
  await page.getByRole('link',{name:'Khám phá kho demo',exact:true}).click();
  await expect(page).toHaveURL(/\/homes$/);
  await page.getByRole('button',{name:'Bộ lọc',exact:true}).click();
  await page.getByRole('button',{name:/^Số phòng ngủ:/}).click();
  await page.getByRole('option',{name:'2 Phòng ngủ',exact:true}).click();
  await expect(page.locator('.property-card')).toHaveCount(1);
  await page.getByRole('link',{name:'Xem chi tiết',exact:true}).click();
  await expect(page).toHaveURL(new RegExp('/homes/'+state.unit.id+'$'));
  await page.getByRole('link',{name:'Chat về căn này ngay',exact:true}).click();
  await expect(page).toHaveURL(new RegExp('/chat\\?unit_id='+state.unit.id+'$'));
  await expect(page.getByText('Đang trao đổi về căn:',{exact:false})).toBeVisible();
  await expect.poll(()=>state.messages.length).toBe(1);
  expect(state.messages[0].sender_role).toBe('CUSTOMER');
  expect(state.messages[0].text).toContain(state.unit.id);
});

test('two browser contexts exchange customer and assigned specialist messages',async ({browser})=>{
  const state=fixture();
  const customerContext=await browser.newContext({viewport:{width:390,height:844}}),staffContext=await browser.newContext();
  try {
    const customer=await customerContext.newPage(),staff=await staffContext.newPage();
    await state.install(customer);await state.install(staff,true);
    await customer.goto('/chat');
    const question='Tôi muốn tìm căn hai phòng ngủ trong ngân sách ba tỷ.';
    const composer=customer.getByPlaceholder(/Nhập nội dung trao đổi cùng chuyên viên/);
    await composer.fill(question);await composer.press('Enter');
    await expect.poll(()=>state.messages.length).toBe(1);
    await staff.goto('/staff/chat');
    await staff.getByRole('button').filter({hasText:'#cleanup-'}).click();
    await expect(staff.getByText(question,{exact:true}).last()).toBeVisible();
    const reply='Tôi sẽ kiểm tra dữ kiện và trao đổi lựa chọn với bạn.';
    const staffComposer=staff.getByLabel('Tin nhắn cho khách hàng');
    await staffComposer.fill(reply);await staffComposer.press('Enter');
    await expect.poll(()=>state.messages.length).toBe(2);
    await expect(customer.getByText(reply,{exact:true})).toBeVisible({timeout:15000});
    expect(state.messages.map(m=>m.sender_role)).toEqual(['CUSTOMER','SALE']);
    expect(state.writes.filter(w=>w.path.endsWith('/messages'))).toHaveLength(2);
    expect(state.writes.some(w=>/sale-ai|analyses/.test(w.path))).toBe(false);
  } finally {await customerContext.close();await staffContext.close();}
});
