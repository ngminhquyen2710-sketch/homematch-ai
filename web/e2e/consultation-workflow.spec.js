import { test,expect } from '@playwright/test';

for (const width of [1440,375])test(`Sale manual consultation controls at ${width}px`,async({page},testInfo)=>{
  await page.setViewportSize({width,height:950});
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}};});
  const writes=[];
  const meta={id:'synthetic-consultation',session_id:'synthetic-session',ticket_id:'synthetic-ticket',assigned_sale:'sale-demo',status:'OPEN',ticket_version:1,requirement_version:null,version:1,last_message_seq:0};
  let profile=null,proposal=null,draft=null,publication=null;
  let delivered=null,linkExpiry=null;
  let outcome=null;
  let outdatedReason=null;
  const property={unit_id:'synthetic-home',unit_version:1,title:'Căn hộ minh họa Riverside',price:2800000000,bedrooms:2,area:70,district:'Thủ Đức',evidence:{},match_assessment:null};
  await page.route('**/api/hm/**',async route=>{
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    const method=route.request().method();
    const body=method==='POST' || method==='PUT'?route.request().postDataJSON():null;
    if(body)writes.push({path,body});
    let json={items:[],projects:[]};
    if(path==='/auth/me')json={id:'sale-demo',username:'Synthetic Sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,permissions:{sales:true},memberships:[]};
    else if(path==='/sale/consultation-workflow')json={enabled:true};
    else if(path==='/sale/conversations')json={conversations:[{...meta,latest_text:'Yêu cầu minh họa đã có',unread_count:0},{...meta,id:'synthetic-other',latest_text:'Khách minh họa thứ hai',unread_count:0}],total:2,next_offset:null};
    else if(path==='/sale/conversations/unread')json={conversations:0,messages:0};
    else if(path==='/sale/consultation-duplicates')json={consultations:[]};
    else if(path==='/sale/consultations')json=meta;
    else if(path==='/conversations/synthetic-consultation')json=meta;
    else if(path==='/conversations/synthetic-other')json={...meta,id:'synthetic-other'};
    else if(path.endsWith('/messages'))json={messages:[],next_before_seq:null};
    else if(path.endsWith('/read'))json={last_read_seq:0};
    else if(path==='/sale-ai/availability')json={mode:'OFF',available:false,blocking_reason:'AI_DISABLED'};
    else if(path.endsWith('/workflow'))json={conversation:meta,outcome,outdated_reason:outdatedReason,intake:{intake:'Yêu cầu minh họa: 2 phòng ngủ trong khoảng 3 tỷ.',enquiry_reference:'demo-enquiry'},requirement:profile?{version:1,profile,confirmation_kind:'SALE_EXTERNAL'}:null,proposal,draft,publication,follow_ups:[],sharing:{link_max_days:7,expires_at:linkExpiry,delivered_at:delivered,opened_at:null},business_status:{state:outcome?.state==='PAUSED'?'PAUSED':!meta.requirement_version?'NEEDS_CLARIFICATION':outdatedReason?'REQUIRES_REVISION':delivered?'SHARED_WITH_BUYER':publication?'APPROVED_AWAITING_SHARING':draft?'AWAITING_SALE_REVIEW':profile?'READY_TO_SEARCH':'NEEDS_CLARIFICATION'}};
    else if(path.endsWith('/criteria/patch')){proposal={id:'p',version:1,profile:body.patch};json={proposal_id:'p',version:1};}
    else if(path.endsWith('/criteria/external-confirm')){profile=proposal.profile;proposal=null;meta.requirement_version=1;meta.ticket_version=2;json={status:'CONFIRMED',requirement_version:1};}
    else if(path.endsWith('/assistant-runs')){draft={id:'d',version:1,status:'EDITABLE',items:[property],introduction:'Một căn đáp ứng điều kiện trong kho minh họa.'};json={draft_id:'d',items_count:1};}
    else if(path.endsWith('/manual-candidates'))json={properties:[{...property,id:property.unit_id,version:1}]};
    else if(path.endsWith('/approve-send')){publication={id:'pub'};draft.status='SENT';json={publication_id:'pub'};}
    else if(path.endsWith('/share')){linkExpiry=body.expires_at;json={token:'synthetic-private-token',agency_slug:'synthetic-agency',host:null,expires_at:linkExpiry};}
    else if(path.endsWith('/delivery')){delivered=body.delivered_at;json={status:'DELIVERY_RECORDED'};}
    else if(path.endsWith('/outcome')){outcome=body;meta.status='CLOSED';meta.version++;json={status:body.state};}
    else if(path.endsWith('/reopen')){outcome={...outcome,state:null};meta.status='OPEN';meta.version++;meta.requirement_version=null;profile=null;publication=null;draft=null;json={status:'OPEN',requires_confirmation:true};}
    await route.fulfill({json});
  });
  await page.goto('/staff/chat');
  await page.getByText('Bắt đầu tư vấn từ yêu cầu có sẵn',{exact:true}).click();
  await page.getByLabel('Mã yêu cầu từ nguồn của bạn (không bắt buộc)').fill('demo-enquiry');
  await page.getByLabel('Nội dung yêu cầu',{exact:true}).fill('Yêu cầu minh họa: 2 phòng ngủ trong khoảng 3 tỷ.');
  await page.getByRole('button',{name:'Tạo tư vấn',exact:true}).click();
  if(width===375)await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
  const panel=page.getByRole('region',{name:'Chuẩn bị và duyệt tư vấn'});
  await expect(panel.getByRole('heading',{name:'Hồ sơ tư vấn'})).toBeVisible();
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('3000000000');
  await panel.getByLabel('Phòng ngủ tối thiểu').fill('2');
  await panel.getByLabel('Ngân sách bao gồm').selectOption('PROPERTY_PRICE');
  await panel.getByLabel('Giới hạn ngân sách').selectOption('FIRM');
  await panel.getByRole('button',{name:'Đề xuất nhu cầu để khách xác nhận'}).click();
  await panel.getByText('Ghi nhận khách đã đồng ý qua kênh bên ngoài',{exact:true}).click();
  await panel.getByLabel('Thời gian khách đồng ý').fill('2026-10-07T14:00');
  await panel.getByLabel('Nội dung đã thống nhất').fill('Khách minh họa đồng ý ngân sách chỉ giá nhà và hai phòng ngủ.');
  await panel.getByRole('button',{name:'Ghi nhận khách đã đồng ý',exact:true}).click();
  await panel.getByRole('button',{name:'Tìm căn theo nhu cầu đã xác nhận'}).click();
  await expect(panel.getByText(property.title,{exact:true})).toBeVisible();
  await panel.getByRole('textbox',{name:'Lời tư vấn',exact:true}).fill('Lời tư vấn chưa lưu cần được giữ lại.');
  await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('2900000000');
  if(width===375)await page.getByRole('button',{name:'Danh sách hội thoại',exact:true}).click();
  await page.getByText('Khách minh họa thứ hai',{exact:true}).click();
  if(width===375)await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
  await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();
  await expect(panel.getByLabel('Ngân sách (VNĐ)',{exact:true})).toHaveValue('3000000000');
  await expect(panel.getByRole('textbox',{name:'Lời tư vấn',exact:true})).toHaveValue('Một căn đáp ứng điều kiện trong kho minh họa.');
  if(width===375)await page.getByRole('button',{name:'Danh sách hội thoại',exact:true}).click();
  await page.getByText('Yêu cầu minh họa đã có',{exact:true}).click();
  if(width===375)await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
  await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();
  await expect(panel.getByLabel('Ngân sách (VNĐ)',{exact:true})).toHaveValue('2900000000');
  await expect(panel.getByRole('textbox',{name:'Lời tư vấn',exact:true})).toHaveValue('Lời tư vấn chưa lưu cần được giữ lại.');
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('3000000000');
  await panel.getByRole('button',{name:'Bỏ căn này',exact:true}).click();
  await panel.getByRole('button',{name:'Kiểm tra cập nhật',exact:true}).click();
  await expect(panel.getByRole('textbox',{name:'Lời tư vấn',exact:true})).toHaveValue('Lời tư vấn chưa lưu cần được giữ lại.');
  await expect(panel.getByText(property.title,{exact:true})).toHaveCount(0);
  await panel.getByRole('button',{name:'Xem căn khác đủ điều kiện',exact:true}).click();
  await panel.getByLabel('Thêm hoặc thay căn').selectOption(property.unit_id);
  await panel.getByRole('button',{name:'Thêm vào bản nháp',exact:true}).click();
  await panel.getByRole('textbox',{name:'Lời tư vấn',exact:true}).fill('Một căn đáp ứng điều kiện trong kho minh họa.');
  await expect(panel.getByRole('button',{name:'Duyệt và đăng vào hội thoại'})).toBeEnabled();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath(`workflow-${width}.png`),fullPage:true});
  await panel.getByRole('button',{name:'Duyệt và đăng vào hội thoại'}).scrollIntoViewIfNeeded();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath(`workflow-review-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await panel.getByRole('button',{name:'Duyệt và đăng vào hội thoại'}).click();
  await expect(panel.getByText('Đã duyệt · Chờ chia sẻ',{exact:true})).toBeVisible();
  await panel.getByLabel('Thời điểm liên kết hết hạn').fill('2026-10-10T12:00');
  await panel.getByRole('button',{name:'Tạo hoặc cấp lại liên kết riêng'}).click();
  await expect(panel.getByLabel('Liên kết riêng',{exact:true})).toHaveValue(/\/result\?agency=synthetic-agency#token=synthetic-private-token/);
  await expect(panel.getByText('Chưa ghi nhận gửi cho khách.',{exact:true})).toBeVisible();
  await panel.getByText('Ghi nhận bạn đã gửi qua kênh thủ công',{exact:true}).click();
  await panel.getByLabel('Thời gian đã gửi').fill('2026-10-08T14:00');
  await panel.getByRole('textbox',{name:'Ghi chú gửi thực tế',exact:true}).fill('Sale minh họa đã gửi liên kết trong tin nhắn cho khách.');
  await panel.getByRole('button',{name:'Lưu ghi nhận đã gửi'}).click();
  await expect(panel.getByText('Đã chia sẻ',{exact:true})).toBeVisible();
  await panel.getByRole('heading',{name:'Chia sẻ bản tư vấn đã duyệt'}).scrollIntoViewIfNeeded();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath(`sharing-${width}.png`),fullPage:true});
  if(width===1440){
    await panel.getByLabel('Liên kết riêng',{exact:true}).scrollIntoViewIfNeeded();
    await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}));
    await page.screenshot({path:testInfo.outputPath('sharing-link-1440.png'),fullPage:true});
    await panel.getByRole('button',{name:'Lưu ghi nhận đã gửi'}).scrollIntoViewIfNeeded();
    await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}));
    await page.screenshot({path:testInfo.outputPath('sharing-controls-1440.png'),fullPage:true});
  }
  await panel.getByText('Tạm dừng hoặc đóng tư vấn',{exact:true}).click();
  outdatedReason='Căn minh họa: tình trạng còn bán đã thay đổi; cần chuyên viên kiểm tra lại.';
  await panel.getByRole('button',{name:'Kiểm tra cập nhật',exact:true}).click();
  await expect(panel.getByText('Cần chuẩn bị lại',{exact:true})).toBeVisible();
  await expect(panel.getByRole('button',{name:'Tạo hoặc cấp lại liên kết riêng'})).toBeDisabled();
  await expect(panel.getByRole('button',{name:'Sao chép liên kết riêng'})).toBeDisabled();
  await expect(panel.getByRole('button',{name:'Thu hồi liên kết riêng'})).toBeEnabled();
  await panel.getByRole('heading',{name:'Hồ sơ tư vấn'}).scrollIntoViewIfNeeded();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath(`outdated-workflow-${width}.png`),fullPage:true});
  await panel.getByLabel('Ghi chú và bước tiếp theo').fill('Khách minh họa sẽ tiếp tục trao đổi bằng điện thoại.');
  await panel.getByRole('button',{name:'Lưu trạng thái tư vấn',exact:true}).click();
  await expect(panel.getByText('Đã tạm dừng',{exact:true})).toBeVisible();
  await panel.getByLabel('Tôi đã kiểm tra nhu cầu và tình trạng kho nhà hiện tại').check();
  await panel.getByRole('button',{name:'Mở lại và yêu cầu xác nhận mới',exact:true}).scrollIntoViewIfNeeded();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath(`outcome-${width}.png`),fullPage:true});
  await panel.getByRole('button',{name:'Mở lại và yêu cầu xác nhận mới',exact:true}).click();
  await expect(panel.getByRole('button',{name:'Tìm căn theo nhu cầu đã xác nhận'})).toBeDisabled();
  expect(writes.filter(x=>x.path.endsWith('/assistant-runs'))).toHaveLength(1);
  expect(writes.find(x=>x.path.endsWith('/criteria/patch')).body.patch.bedrooms).toBe(2);
  expect(writes.find(x=>x.path.endsWith('/criteria/external-confirm')).body.source).toBe('PHONE');
  expect(writes.some(x=>x.path.startsWith('/sale-ai/'))).toBe(false);
  expect(writes.find(x=>x.path.endsWith('/delivery')).body.channel).toBe('MANUAL_MESSAGE');
});
