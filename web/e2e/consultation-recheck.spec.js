import {test,expect} from '@playwright/test';

const home={unit_id:'synthetic-home',title:'Căn minh họa',price:2800000000,bedrooms:2,area:70,district:'Thủ Đức',evidence:{}};
async function fixture(page) {
  const writes=[];
  const state={version:1,bedrooms:2,proposal:null,draft:{id:'draft-one',version:1,status:'EDITABLE',items:[home],introduction:'Lời tư vấn minh họa đã lưu.'}};
  await page.setViewportSize({width:1440,height:950});
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}};});
  const meta=id=>({id,assigned_sale:'sale-demo',status:'OPEN',ticket_version:id==='one'?state.version:1,
    requirement_version:id==='one'?state.version:1,version:1,last_message_seq:0});
  await page.route('**/api/hm/**',async route=>{
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    const method=route.request().method();
    const body=['POST','PUT'].includes(method)?route.request().postDataJSON():null;
    let json={items:[],projects:[]};
    if(path==='/auth/me')json={id:'sale-demo',username:'Synthetic Sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,permissions:{sales:true},memberships:[]};
    else if(path==='/sale/consultation-workflow')json={enabled:true};
    else if(path==='/sale/conversations')json={conversations:[{...meta('one'),latest_text:'Khách minh họa một'},{...meta('two'),latest_text:'Khách minh họa hai'}],total:2,next_offset:null};
    else if(path==='/sale/conversations/unread')json={conversations:0,messages:0};
    else if(path==='/sale-ai/availability')json={mode:'OFF',available:false};
    else if(path.endsWith('/messages'))json={messages:[],next_before_seq:null};
    else if(path.endsWith('/read'))json={last_read_seq:0};
    else if(path.endsWith('/criteria/patch')){
      writes.push({path,body});state.proposal={id:'saved-proposal',version:3,profile:body.patch};json={proposal_id:state.proposal.id,version:3};
    }else if(path.includes('/drafts/') && method==='PUT'){
      writes.push({path,body});state.draft={...state.draft,version:state.draft.version+1,introduction:body.introduction,items:body.unit_ids.map(()=>home)};json=state.draft;
    }else if(path.endsWith('/workflow')){
      const id=path.includes('/one/')?'one':'two';
      json={conversation:meta(id),intake:{intake:'Yêu cầu minh họa'},requirement:{version:id==='one'?state.version:1,profile:{budget:3000000000,bedrooms:id==='one'?state.bedrooms:2,budget_basis:'PROPERTY_PRICE',budget_limit:'FIRM'}},
        proposal:id==='one'?state.proposal:null,draft:id==='one'?state.draft:null,publication:null,follow_ups:[],sharing:{link_max_days:0},business_status:{state:'READY_TO_SEARCH'}};
    }else if(path.startsWith('/conversations/'))json=meta(path.split('/')[2]);
    await route.fulfill({json});
  });
  await page.goto('/staff/chat');
  await page.getByText('Khách minh họa một',{exact:true}).click();
  const panel=page.getByRole('region',{name:'Chuẩn bị và duyệt tư vấn'});
  await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();
  await expect(panel.getByLabel('Phòng ngủ tối thiểu')).toHaveValue('2');
  return {state,writes,panel,
    away:()=>page.getByText('Khách minh họa hai',{exact:true}).click(),
    back:()=>page.getByText('Khách minh họa một',{exact:true}).click()};
}

for(const change of ['confirmed','pending'])test(`dirty needs require explicit review after ${change} drift`,async({page},testInfo)=>{
  const {state,writes,panel,away,back}=await fixture(page);
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('2900000000');
  await away();
  if(change==='confirmed'){state.version=2;state.bedrooms=3;}
  else state.proposal={id:'new-pending',version:2,profile:{budget:3000000000,bedrooms:3,budget_basis:'PROPERTY_PRICE',budget_limit:'FIRM'}};
  await back();
  await expect(panel.getByText(/Hồ sơ đã thay đổi ở phiên khác/)).toBeVisible();
  await panel.getByText(change==='confirmed'?'Nhu cầu và điểm cần làm rõ':'Kiểm tra bản nhu cầu đang chờ xác nhận',{exact:true}).click();
  await expect(panel.getByLabel('Ngân sách (VNĐ)',{exact:true})).toHaveValue('2900000000');
  await expect(panel.getByRole('button',{name:'Đề xuất nhu cầu để khách xác nhận'})).toBeDisabled();
  expect(writes).toHaveLength(0);
  if(change==='confirmed'){
    await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
    await page.screenshot({path:testInfo.outputPath('needs-conflict-1440.png'),fullPage:true});
    await page.setViewportSize({width:375,height:950});
    await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
    await page.screenshot({path:testInfo.outputPath('needs-conflict-375.png'),fullPage:true});
    await page.setViewportSize({width:1440,height:950});
  }
  await panel.getByRole('button',{name:'Bỏ sửa nhu cầu và tải bản mới'}).click();
  await expect(panel.getByLabel('Phòng ngủ tối thiểu')).toHaveValue('3');
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('2900000000');
  await panel.getByRole('button',{name:'Đề xuất nhu cầu để khách xác nhận'}).click();
  await expect.poll(()=>writes.length).toBe(1);
  expect(writes[0].body.patch.bedrooms).toBe(3);
  expect(writes[0].body.requirement_version).toBe(change==='confirmed'?2:1);
  expect(writes[0].body.proposal_id).toBe(change==='pending'?'new-pending':null);
});

for(const change of ['id','version'])test(`dirty draft rejects changed draft ${change}`,async({page},testInfo)=>{
  const {state,writes,panel,away,back}=await fixture(page);
  await panel.getByLabel('Lời tư vấn',{exact:true}).fill('Lời tư vấn minh họa chưa lưu.');
  await away();
  state.draft={...state.draft,id:change==='id'?'draft-two':'draft-one',version:2,introduction:'Lời tư vấn mới từ phiên khác.'};
  await back();
  await expect(panel.getByRole('button',{name:'Bỏ sửa bản nháp và tải bản mới'})).toBeVisible();
  await expect(panel.getByRole('button',{name:'Lưu thay đổi bản nháp'})).toBeDisabled();
  expect(writes).toHaveLength(0);
  if(change==='id'){
    await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
    await page.screenshot({path:testInfo.outputPath('draft-conflict-1440.png'),fullPage:true});
  }
  await panel.getByRole('button',{name:'Bỏ sửa bản nháp và tải bản mới'}).click();
  await expect(panel.getByLabel('Lời tư vấn',{exact:true})).toHaveValue('Lời tư vấn mới từ phiên khác.');
  await panel.getByLabel('Lời tư vấn',{exact:true}).fill('Lời tư vấn đã đối chiếu lại.');
  await panel.getByLabel('Lý do chỉnh sửa',{exact:true}).fill('Đã đối chiếu bản mới.');
  await panel.getByRole('button',{name:'Lưu thay đổi bản nháp'}).click();
  await expect.poll(()=>writes.length).toBe(1);
  expect(writes[0].path).toBe('/conversations/one/drafts/'+state.draft.id);
  expect(writes[0].body.version).toBe(2);
});

test('clean cached needs follow fresh server data',async({page})=>{
  const {state,panel,away,back}=await fixture(page);
  await away();state.version=2;state.bedrooms=3;await back();
  await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();
  await expect(panel.getByLabel('Phòng ngủ tối thiểu')).toHaveValue('3');
  await expect(panel.getByText(/Hồ sơ đã thay đổi ở phiên khác/)).toHaveCount(0);
});

const unloadWarned=page=>page.evaluate(()=>{const event=new Event('beforeunload',{cancelable:true});window.dispatchEvent(event);return event.defaultPrevented;});
test('reload warning includes another cached customer and clears only saved sections',async({page})=>{
  const {panel,away,back}=await fixture(page);
  await panel.getByRole('button',{name:'Bỏ căn này'}).click();
  await away();await expect(panel.getByRole('heading',{name:'Hồ sơ tư vấn'})).toBeVisible();
  expect(await unloadWarned(page)).toBe(true);
  await back();await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('2900000000');
  await panel.getByRole('button',{name:'Đề xuất nhu cầu để khách xác nhận'}).click();
  await expect(panel.getByText('Đã đề xuất nhu cầu. Chỉ xác nhận khi khách đã đồng ý.')).toBeVisible();
  expect(await unloadWarned(page)).toBe(true);
  await panel.getByLabel('Lý do chỉnh sửa',{exact:true}).fill('Giữ đánh giá không có căn sau kiểm tra.');
  await panel.getByRole('button',{name:'Lưu thay đổi bản nháp'}).click();
  await expect(panel.getByText('Đã lưu bản nháp chỉnh sửa.')).toBeVisible();
  expect(await unloadWarned(page)).toBe(false);
});

test('open buyer chat expires advice without a server event',async({page},testInfo)=>{
  const now=new Date('2026-10-09T07:00:00Z');
  await page.clock.install({time:now});
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}};});
  await page.route('**/api/hm/**',route=>{
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    let json={items:[],available:false};
    if(path==='/customer/session')json={conversation_id:'buyer',session_id:'guest'};
    else if(path==='/conversations/buyer')json={id:'buyer',assigned_sale_id:'sale',assigned_sale_name:'Chuyên viên minh họa'};
    else if(path.endsWith('/messages'))json={messages:[{id:'recommendation',seq:1,kind:'RECOMMENDATION',sender_role:'SALE',text:'Bản tư vấn minh họa có thời hạn kiểm tra.',payload:{status:'CURRENT',publication_id:'pub',source_fresh_until:new Date(now.getTime()+5000).toISOString(),items:[home]}}]};
    return route.fulfill({json});
  });
  await page.goto('/chat');
  await page.getByRole('button',{name:/1 căn hộ được đề xuất/}).click();
  const interest=page.getByRole('button',{name:'Quan tâm căn này',exact:true});
  await expect(interest).toBeEnabled();
  await page.clock.runFor(5100);
  await expect(interest).toBeDisabled();
  await expect(page.getByText(/Dữ kiện nguồn đã hết thời hạn kiểm tra/)).toBeVisible();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath('expired-chat-1440.png'),fullPage:true});
  await page.setViewportSize({width:375,height:950});
  await page.screenshot({path:testInfo.outputPath('expired-chat-375.png'),fullPage:true});
});
