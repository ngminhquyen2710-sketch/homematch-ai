import { test, expect } from '@playwright/test';

const assessment={percentage:80,earned_points:4,applicable_points:5,assessed_criteria:5,mandatory_eligible:true,reasons:[
  {field:'price',label:'Ngân sách',state:'matched',actual:2800000000},
  {field:'bedrooms',label:'Phòng ngủ',state:'matched',actual:2},
  {field:'district',label:'Khu vực',state:'matched',actual:'Thủ Đức'},
  {field:'area',label:'Diện tích',state:'matched',actual:70},
  {field:'amenities',label:'Tiện ích',state:'unmet',actual:[],details:[{name:'pool',state:'unmet'}]},
]};
const property={unit_id:'synthetic-home',title:'Căn hộ minh họa Riverside',price:2800000000,bedrooms:2,area:70,district:'Thủ Đức',evidence:{},match_assessment:assessment};

async function setup(page, requirementVersion = 1) {
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}};});
  const writes=[];
  let unread=2;
  let published=false;
  const meta={id:'synthetic-old',assigned_sale:'sale-demo',status:'OPEN',version:1,last_message_seq:4,ticket_version:2,requirement_version:requirementVersion};
  await page.route('**/api/hm/**',async route=>{
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    if(route.request().method()==='POST')writes.push({path,body:route.request().postDataJSON()});
    let json={items:[],projects:[]};
    if(path==='/auth/me')json={id:'sale-demo',username:'Synthetic Sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,permissions:{sales:true},memberships:[]};
    else if(path==='/sale/conversations/unread')json={conversations:unread?1:0,messages:unread};
    else if(path==='/sale/conversations')json={conversations:[{...meta,latest_text:'Mình muốn xem thêm các căn phù hợp.',latest_time:'2026-10-08T07:00:00Z',latest_sender_role:'CUSTOMER',unread_count:unread}],total:1,next_offset:null};
    else if(path.endsWith('/read')){unread=0;json={last_read_seq:4};}
    else if(path==='/conversations/synthetic-old')json=meta;
    else if(path.endsWith('/messages'))json={messages:[
      {id:'m1',seq:1,sender_role:'CUSTOMER',kind:'TEXT',text:'Mình cần 2 phòng ngủ, tối đa 3 tỷ.',created_at:'2026-10-07T07:00:00Z'},
      {id:'m2',seq:2,sender_role:'ASSISTANT',kind:'TEXT',text:'Anh/chị muốn ưu tiên khu vực nào?',created_at:'2026-10-07T07:01:00Z'},
      {id:'m3',seq:3,sender_role:'SALE',kind:'CRITERIA_PROPOSAL',payload:{profile:{budget:3000000000,bedrooms:2,preferences:[]},status:'PENDING',proposal_id:'p',version:1},created_at:'2026-10-08T06:30:00Z'},
      {id:'m4',seq:4,sender_role:'SALE',kind:'RECOMMENDATION',text:'Đề xuất đã gửi để anh/chị xem.',payload:{status:'SUPERSEDED',publication_id:'pub',items:[property,{...property,unit_id:'synthetic-home-2',title:'Căn hộ minh họa Garden',match_assessment:null}]},created_at:'2026-10-08T07:00:00Z'},
    ],next_before_seq:null};
    else if(path==='/sale-ai/availability')json={mode:'LIVE',available:true};
    else if(path==='/sale-ai/copilot')json={advice:{1:{status:'done',criteria:{budget_max:3000000000,bedrooms_min:2},note:'Đã nắm ngân sách và số phòng ngủ.',suggested_questions:['Anh/chị muốn ưu tiên khu vực nào?'],ready_to_search:true}}};
    else if(path==='/sale-ai/find')json={criteria:{budget_max:3000000000,bedrooms_min:2},search_snapshot_id:'trusted-snapshot',mode:'rule',checked_count:8,recommendations:[{apartment:{id:'synthetic-home',title:property.title,price:property.price,area_m2:70,bedrooms:2,description:'Mô tả tin đăng dài chỉ cần mở khi muốn đọc thêm.'},match_assessment:assessment}]};
    else if(path.endsWith('/send-properties')){published=true;json={publication_id:'sent'};}
    return route.fulfill({json});
  });
  return {writes, published:()=>published};
}

for(const width of [1440,375])test(`structured transcript, private scores and sending at ${width}px`,async({page},testInfo)=>{
  await page.setViewportSize({width,height:950});
  const fixture=await setup(page);
  await page.goto('/staff/chat');
  if(width===375)await page.getByRole('button',{name:/Điều hướng/}).click();
  await expect(page.getByRole('link',{name:/Chat tư vấn.*1 hội thoại chưa đọc/})).toBeVisible();
  await page.locator('.sales-inbox-item').filter({hasText:'#syntheti'}).click();
  const transcript=page.getByRole('region',{name:'Trao đổi với khách'});
  await expect(transcript.getByText('Căn hộ minh họa Riverside')).toBeVisible();
  await expect(transcript.getByText('Căn hộ minh họa Garden')).toBeVisible();
  await expect(transcript.getByText('Phù hợp 80%')).toBeVisible();
  await expect(transcript.getByText('Đã thay thế',{exact:true})).toBeVisible();
  await expect(transcript.locator('.is-assistant .sales-message-meta')).toContainText('Trợ lý AI');
  await expect(transcript.getByText('Chưa có đánh giá mức phù hợp')).toBeVisible();
  expect(await transcript.locator('.match-group li strong').first().evaluate(el=>parseFloat(getComputedStyle(el).fontSize))).toBeLessThanOrEqual(14);
  if(width===375)await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();
  const ai=page.getByRole('region',{name:'Hồ sơ và đề xuất riêng tư'});
  await ai.getByRole('button',{name:'Tìm căn theo nhu cầu',exact:true}).click();
  await expect(ai.getByText('Phù hợp 80%')).toBeVisible();
  expect(await ai.locator('.send-bar .cp-find').evaluate(el=>getComputedStyle(el).backgroundColor)).not.toBe('rgba(0, 0, 0, 0)');
  await expect(ai.locator('.apt-raw')).toHaveJSProperty('open',false);
  await ai.getByText('Xem mô tả gốc',{exact:true}).click();
  await expect(ai.locator('.apt-raw')).toHaveJSProperty('open',true);
  await expect(ai.locator('.apt-raw')).toContainText('Mô tả tin đăng dài chỉ cần mở khi muốn đọc thêm.');
  await ai.getByRole('button',{name:/Gửi 1 căn cho khách/}).click();
  expect(fixture.published()).toBe(true);
  expect(fixture.writes.find(x=>x.path.endsWith('/send-properties')).body.search_snapshot_id).toBe('trusted-snapshot');
  if(width===375)await page.getByRole('button',{name:'Trao đổi',exact:true}).click();
  const composer=page.getByLabel('Tin nhắn cho khách hàng');
  await composer.fill('Bản nháp với nhiều thông tin\nVẫn được giữ khi chuyển không gian.');
  if(width===375){await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();await page.getByRole('button',{name:'Trao đổi',exact:true}).click();await expect(composer).toHaveValue('Bản nháp với nhiều thông tin\nVẫn được giữ khi chuyển không gian.');}
  await page.screenshot({path:testInfo.outputPath(`sales-chat-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
});

test('static guide has a readable mobile layout and valid local sections',async({page},testInfo)=>{
  await page.setViewportSize({width:375,height:900});
  await page.goto('/guides/sales-ai.html');
  await expect(page.getByRole('heading',{name:/Từ một cuộc trò chuyện/})).toBeVisible();
  await page.getByRole('link',{name:'Đọc mức phù hợp',exact:true}).click();
  await expect(page.getByRole('heading',{name:'4. Đọc mức phù hợp'})).toBeInViewport();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.screenshot({path:testInfo.outputPath('sales-guide-mobile.png'),fullPage:true});
});

test('buyers see the published score and cannot act on a superseded proposal',async({page})=>{
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}};});
  await page.route('**/api/hm/**',route=>{
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    let json={items:[],projects:[],available:false};
    if(path==='/customer/session')json={conversation_id:'buyer',session_id:'guest'};
    else if(path==='/conversations/buyer')json={id:'buyer',assigned_sale_id:'specialist',assigned_sale_name:'Chuyên viên minh họa'};
    else if(path==='/conversations/buyer/messages')json={messages:[
      {id:'current',seq:1,sender_role:'SALE',kind:'RECOMMENDATION',text:'Đề xuất hiện tại',payload:{status:'CURRENT',publication_id:'pub-current',items:[property]}},
      {id:'old',seq:2,sender_role:'SALE',kind:'RECOMMENDATION',text:'Đề xuất trước',payload:{status:'SUPERSEDED',publication_id:'pub-old',items:[property]}},
    ]};
    return route.fulfill({json});
  });
  await page.goto('/chat');
  const toggles=page.getByRole('button',{name:/1 căn hộ được đề xuất/});
  await expect(toggles).toHaveCount(2);
  await toggles.nth(0).click(); await toggles.nth(1).click();
  await expect(page.getByText('Phù hợp 80%',{exact:true})).toHaveCount(2);
  const actions=page.getByRole('button',{name:'Quan tâm căn này',exact:true});
  await expect(actions.nth(0)).toBeEnabled(); await expect(actions.nth(1)).toBeDisabled();
});


test('assigned sales can send AI results without a customer confirmation form', async ({page}) => {
  const fixture = await setup(page, null);
  await page.goto('/staff/chat');
  await page.locator('.sales-inbox-item').filter({hasText:'#syntheti'}).click();
  const ai = page.getByRole('region', {name:'Hồ sơ và đề xuất riêng tư'});
  await ai.getByRole('button', {name:'Tìm căn theo nhu cầu',exact:true}).click();
  const send = ai.getByRole('button', {name:/Gửi 1 căn cho khách/});
  await expect(send).toBeEnabled();
  await expect(ai.getByRole('button', {name:'Gửi nhu cầu để khách xác nhận'})).toHaveCount(0);
  await send.click();
  await expect(ai.getByText('✓ Đã gửi cho khách, khách sẽ thấy ngay trong khung chat.')).toBeVisible();
  expect(fixture.published()).toBe(true);
  expect(fixture.writes.some(item=>item.path.endsWith('/criteria/proposals'))).toBe(false);
});
