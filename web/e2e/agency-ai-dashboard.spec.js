import {test,expect} from '@playwright/test';

const policy={version:2,enabled:true,automatic_analysis:true,preset_version:'approved-v1',language:'vi',tone:'PROFESSIONAL',allowed_project_ids:[],input_character_limit:12000};
const base={days:30,server_time:'2026-10-07T05:30:00Z',environment:'PRODUCTION',billing_manage:true,term_ends_at:'2026-11-06T05:30:00Z',
  balance:{granted:1000,used:280,reserved:20,available:700},totals:{operations:310,completed:280,pending:20,released:10,credits:280},
  policy,bounds:{approved_presets:['approved-v1'],max_input_characters:16000,automatic_allowed:true},
  daily:Array.from({length:30},(_,i)=>({day:`2026-09-${String(i+1).padStart(2,'0')}`,credits:i%6===0?0:8+i%9,operations:14})),
  features:[{feature:'LIVE',credits:210,operations:230},{feature:'MANUAL',credits:50,operations:60},{feature:'ANALYSIS',credits:20,operations:20}],
  actors:[{actor_id:'staff-1',actor_kind:'MEMBER',name:'Nguyễn Minh Anh',credits:180,operations:200},{actor_id:'staff-2',actor_kind:'MEMBER',name:'Trần Hoàng Nam',credits:80,operations:90},{actor_id:'api-1',actor_kind:'API',name:'API',credits:20,operations:20}],
  grants:[{id:'grant-1',kind:'TERM',actions:1000,available:700,used:280,expires_at:'2026-11-06T05:30:00Z'}],
  history:[{...policy,changed_by:'Quản trị viên',changed_at:'2026-10-07T05:00:00Z'},{...policy,version:1,automatic_analysis:false,changed_by:'Quản trị viên',changed_at:'2026-10-01T05:00:00Z'}]};
const activity={id:'11111111-1111-4111-8111-111111111111',actor_name:'Nguyễn Minh Anh',feature:'LIVE',state:'COMMITTED',job_state:'SUCCEEDED',actions:1,payer:'TENANT',created_at:'2026-10-07T05:00:00Z',finished_at:'2026-10-07T05:00:02Z'};
async function setup(page,{sale=false,empty=false,failure=false,conflict=false}={}){
  const writes=[],reads=[];let current=structuredClone(base);
  if(empty){current.balance=null;current.grants=[];current.actors=[];current.features=[];current.totals={operations:0,completed:0,pending:0,released:0,credits:0};current.daily=current.daily.map(d=>({...d,credits:0,operations:0}));}
  await page.route('**/api/hm/**',async route=>{
    const url=new URL(route.request().url()),path=url.pathname.replace('/api/hm','');reads.push(path);
    let data={items:[]};
    if(path==='/auth/me')data={id:'admin',username:'Quản trị viên',role:sale?'SALE':'ADMIN',tenant_mode:true,membership_id:'membership',membership_role:sale?'SALE':'OWNER',tenant_name:'Đại lý thử nghiệm',memberships:[],sales_capability:true,permissions:{sales:true,ai_manage:!sale,billing_manage:!sale}};
    else if(path==='/workspace')data={tenant:{name:'Đại lý thử nghiệm',environment:'PRODUCTION',state:'ACTIVE'},membership:{role:sale?'SALE':'OWNER'},permissions:{ai_manage:!sale}};
    else if(path==='/workspace/ai-dashboard'){
      if(failure)return route.fulfill({status:503,json:{detail:'Dữ liệu tạm thời không khả dụng'}});
      data={...current,days:Number(url.searchParams.get('days'))};
    }else if(path==='/workspace/ai-activity')data={items:empty||url.searchParams.get('state')==='UNKNOWN'?[]:[activity],next_cursor:null};
    else if(path.startsWith('/workspace/ai-activity/'))data={operation:{...activity,model_version:'approved-model',prompt_version:'sales-legacy-v1',agency_policy_version:2,inventory_version:42,input_revision:8,conversation_id:'conversation-1'},attempts:[{state:'SUCCEEDED',input_tokens:420,output_tokens:110,cost_coverage:'UNKNOWN',dispatched_at:activity.created_at}]};
    else if(path==='/workspace/ai-policy'&&route.request().method()==='PATCH'){
      writes.push(route.request().postDataJSON());
      if(conflict)return route.fulfill({status:409,json:{detail:'Agency policy version changed'}});
      current.policy={...writes.at(-1),version:current.policy.version+1};data=current.policy;
    }
    await route.fulfill({json:data});
  });
  await page.goto('/workspace/ai');return {writes,reads};
}

test('shared balance, evidence and responsive admin layout',async({page})=>{
  await page.setViewportSize({width:1440,height:1000});await setup(page);
  await expect(page.getByRole('heading',{name:'Một số dư cho cả đội ngũ'})).toBeVisible();
  await expect(page.getByRole('link',{name:'Nạp thêm credits'})).toHaveAttribute('href','/workspace/billing');
  await expect(page.getByRole('link',{name:'Nạp thêm credits'})).toHaveCSS('color','rgb(255, 255, 255)');
  await expect(page.getByRole('img',{name:'Credits đã sử dụng theo ngày'})).toBeVisible();
  await expect(page.getByText('Nguyễn Minh Anh')).toBeVisible();
  await page.screenshot({path:'../data/ai-dashboard-desktop.png',fullPage:true});
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:'../data/ai-dashboard-mobile.png',fullPage:true});
});
test('activity filters, safe detail and keyboard focus restoration',async({page})=>{
  await setup(page);await page.getByRole('tab',{name:'Hoạt động & lịch sử'}).click();
  const view=page.getByRole('button',{name:/Xem lượt AI/});await view.click();
  await expect(page.getByRole('heading',{name:'Chi tiết lượt AI'})).toBeVisible();
  await page.screenshot({path:'../data/ai-dashboard-activity.png',fullPage:true});
  await expect(page.getByText('Chưa đủ bằng chứng chi phí')).toBeVisible();
  await page.getByRole('button',{name:'Đóng chi tiết'}).click();await expect(view).toBeFocused();
  await page.getByRole('combobox',{name:/^Trạng thái/}).selectOption('UNKNOWN');
  await expect(page.getByText('Không có hoạt động phù hợp')).toBeVisible();
});
test('supported modes save while chatbot stays in scope without scheduling controls',async({page})=>{
  const {writes}=await setup(page);await page.getByRole('tab',{name:'Chế độ & cấu hình'}).click();
  await expect(page.getByRole('radio')).toHaveCount(3);
  await expect(page.getByRole('heading',{name:'Chatbot trả lời khách'})).toBeVisible();
  await expect(page.getByRole('checkbox',{name:'Bật chatbot'})).toBeVisible();
  await page.getByRole('checkbox',{name:'Bật chatbot'}).check();
  await expect(page.getByText(/lịch hoạt động|Lịch chatbot/)).toHaveCount(0);
  const modes=page.getByRole('group',{name:'Chế độ hỗ trợ AI'});
  expect((await modes.boundingBox()).height).toBeLessThan(500);
  expect((await page.getByRole('radio',{name:/Không dùng AI/}).boundingBox()).width).toBeLessThan(25);
  await page.screenshot({path:'../data/ai-dashboard-settings.png',fullPage:true});
  await page.getByRole('radio',{name:/Hỗ trợ theo yêu cầu/}).check();await page.getByRole('button',{name:'Lưu chính sách'}).click();
  await expect.poll(()=>writes.length).toBe(1);expect(writes[0]).toMatchObject({version:2,enabled:true,automatic_analysis:false,chatbot_enabled:true});
  await expect(page.getByRole('radio',{name:/Hỗ trợ theo yêu cầu/})).toBeChecked();
  await page.getByRole('radio',{name:/Không dùng AI/}).check();await page.getByRole('button',{name:'Lưu chính sách'}).click();
  await expect.poll(()=>writes.length).toBe(2);expect(writes[1]).toMatchObject({version:3,enabled:false,automatic_analysis:false,chatbot_enabled:false});
  await expect(page.getByRole('radio',{name:/Không dùng AI/})).toBeChecked();
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  expect((await modes.boundingBox()).height).toBeLessThan(700);
  await page.screenshot({path:'../data/ai-dashboard-settings-mobile.png',fullPage:true});
});
test('policy conflict keeps draft and requires deliberate recovery',async({page})=>{
  await setup(page,{conflict:true});await page.getByRole('tab',{name:'Chế độ & cấu hình'}).click();
  await page.getByRole('radio',{name:/Không dùng AI/}).check();await page.getByRole('button',{name:'Lưu chính sách'}).click();
  await expect(page.getByRole('alert').filter({hasText:'Dữ liệu hoặc điều kiện đã thay đổi'})).toBeVisible();await expect(page.getByRole('radio',{name:/Không dùng AI/})).toBeChecked();
});
test('Sales cannot view dashboard or issue admin requests',async({page})=>{
  const {reads}=await setup(page,{sale:true});await expect(page.getByRole('heading',{name:'Quyền quản trị AI'})).toBeVisible();
  expect(reads).not.toContain('/workspace/ai-dashboard');await expect(page.locator('a[href="/staff/usage"]')).toHaveCount(0);
});
test('empty and failed reads do not invent a balance',async({page})=>{
  await setup(page,{empty:true});await expect(page.getByText('Chưa có hoạt động AI',{exact:true})).toBeVisible();await expect(page.getByText('Chưa có dữ liệu',{exact:true}).first()).toBeVisible();
});
test('failed dashboard has recovery and no stale balance',async({page})=>{
  await setup(page,{failure:true});await expect(page.getByRole('alert')).toBeVisible();await expect(page.getByRole('button',{name:'Thử tải lại'})).toBeVisible();await expect(page.getByRole('heading',{name:'Một số dư cho cả đội ngũ'})).toHaveCount(0);
});
