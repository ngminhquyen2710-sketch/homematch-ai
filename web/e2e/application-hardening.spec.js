import { test, expect } from '@playwright/test';
process.env.PW_TEST_SCREENSHOT_NO_FONTS_READY='1';

const unit = i => ({id:`synthetic-${i}`,title:'Nhà Việt Nam 🏡 東京 مرحبا '+ 'Tên rất dài '.repeat(20),price:3e9,area:70,bedrooms:2,availability:'AVAILABLE',media:[],district:'Quận 1',property_type:'APARTMENT'});
async function fixtures(page, actor=null) {
  await page.route('**/*', route => new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort());
  await page.route('**/api/hm/**', route => {
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    if(path==='/auth/me') return route.fulfill({status:actor?200:401,json:actor || {detail:'Vui lòng đăng nhập.'}});
    const data=path==='/workspace'?{tenant:{name:'Synthetic agency',state:'ACTIVE',environment:'SANDBOX'},membership:{role:'OWNER'},permissions:{key_manage:true},usage:{personal:{},shared:null},counts:{},capacity:{}}:path==='/catalog/projects'?{projects:[]}:path==='/catalog/filters'?{districts:[]}:path==='/capabilities'?{customer_ai_enabled:false}:path==='/catalog/properties'?{items:[],next_offset:null,total:0}:{items:[],total:0,next_offset:null};
    return route.fulfill({json:data});
  });
}
const fit=async page => expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(()=>innerWidth+1));

test('catalog renders 1000 multilingual records in batches and validates URL price bounds', async ({page}) => {
  await fixtures(page);
  await page.route('**/api/hm/catalog/properties?*',route=> {
    const offset=Number(new URL(route.request().url()).searchParams.get('offset'));
    return route.fulfill({json:{items:Array.from({length:100},(_,i)=>unit(offset+i)),next_offset:offset<900?offset+100:null,total:1000}});
  });
  await page.setViewportSize({width:375,height:812});
  await page.goto('/homes?budget_min=invalid&budget_max=Infinity');
  await expect(page.locator('.property-card')).toHaveCount(24);
  await expect(page.getByRole('button',{name:/Xem thêm căn hộ/})).toContainText('24/1000');
  await fit(page);
  await page.getByRole('button',{name:/Xem thêm căn hộ/}).click();
  await expect(page.locator('.property-card')).toHaveCount(48);
  await page.screenshot({path:'../data/application-hardening-20261007/catalog-multilingual-375.png',fullPage:false});
  await page.emulateMedia({forcedColors:'active',reducedMotion:'reduce'});
  await page.getByRole('button',{name:'Bộ lọc',exact:false}).first().click();
  await page.getByLabel('Khoảng giá cận dưới',{exact:true}).focus();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByLabel('Khoảng giá cận dưới',{exact:true})).toHaveValue('1100000000');
});

test('catalog failure offers retry without pretending no-match; repeated cursor terminates', async ({page}) => {
  await fixtures(page); let bad=true;
  await page.route('**/api/hm/catalog/properties?*',route=>bad?route.fulfill({json:{items:[],next_offset:0}}):route.fulfill({json:{items:[unit(1)],next_offset:null}}));
  await page.goto('/homes');
  await expect(page.getByRole('alert').filter({hasText:'Phân trang'})).toBeVisible();
  await expect(page.getByText('Không tìm thấy căn hộ phù hợp bộ lọc')).toHaveCount(0);
  bad=false;await page.getByRole('button',{name:'Thử tải lại kho căn'}).click();
  await expect(page.locator('.property-card')).toHaveCount(1);
});

for(const status of [400,401,403,404,429,500]) test(`property detail handles ${status} with truthful recovery`, async ({page})=>{
  await fixtures(page);
  await page.route('**/api/hm/catalog/properties/synthetic',route=>route.fulfill({status,json:{}}));
  await page.setViewportSize({width:375,height:812});
  await page.goto('/homes/synthetic');
  await expect(page.getByRole('heading',{name:status===404?'Không tìm thấy căn hộ':'Chưa thể tải thông tin căn hộ'})).toBeVisible();
  await fit(page);
  if(status!==404) await expect(page.getByRole('button',{name:'Thử tải lại',exact:true})).toBeVisible();
});

test('offline request keeps property recovery usable and skip link reaches content',async({page})=>{
  await fixtures(page);
  await page.route('**/api/hm/catalog/properties/synthetic',route=>route.abort('internetdisconnected'));
  await page.goto('/homes/synthetic');
  await expect(page.getByText(/Mất kết nối với máy chủ/)).toBeVisible();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link',{name:'Bỏ qua điều hướng'})).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('main').first()).toBeFocused();
});

test('malformed render data reaches the Vietnamese error boundary and can recover',async({page})=>{
  await fixtures(page);let bad=true;
  await page.route('**/api/hm/catalog/projects',route=>route.fulfill({json:{projects:bad?{}:[]}}));
  await page.goto('/homes');
  await page.getByRole('button',{name:'Bộ lọc',exact:false}).first().click();
  await expect(page.getByRole('heading',{name:'Trang chưa thể hiển thị'})).toBeVisible();
  await page.screenshot({path:'../data/application-hardening-20261007/render-error.png',fullPage:true});
  bad=false;await page.getByRole('button',{name:'Thử tải lại',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Trang chưa thể hiển thị'})).toHaveCount(0);
});

test('workspace mutation admits one of ten concurrent submits and preserves failed inputs',async({page})=>{
  const actor={id:'synthetic',role:'ADMIN',tenant_mode:true,membership_id:'m',membership_role:'OWNER',memberships:[],permissions:{key_manage:true}};
  await fixtures(page,actor);let posts=0;
  await page.route('**/api/hm/workspace/api-keys',async route=>{
    if(route.request().method()==='POST'){posts++;await new Promise(resolve=>setTimeout(resolve,150));return route.fulfill({status:500,json:{}});}
    return route.fulfill({json:{items:[]}});
  });
  await page.goto('/workspace/keys');
  await page.getByLabel('Tên khóa',{exact:true}).fill('synthetic 🏡');
  await page.getByLabel('Hết hạn',{exact:false}).fill('2026-11-01T12:00');
  await page.getByLabel('Mật khẩu hiện tại',{exact:true}).first().fill('synthetic-password');
  await page.getByRole('checkbox').first().check();
  await page.getByRole('button',{name:'Tạo khóa',exact:true}).evaluate(button=>{for(let i=0;i<10;i++)button.form.requestSubmit();});
  await expect.poll(()=>posts).toBe(1);
  await expect(page.getByRole('alert').filter({hasText:/Dịch vụ tạm thời/})).toBeVisible();
  await expect(page.getByLabel('Tên khóa',{exact:true})).toHaveValue('synthetic 🏡');
});

test('all protected route families recover from unavailable authentication without rendering private data',async({page})=>{
  await fixtures(page);
  await page.route('**/api/hm/auth/me',route=>route.fulfill({status:503,json:{}}));
  for(const path of ['/staff','/staff/accounts','/staff/audit','/staff/chat','/staff/consultations','/staff/projects','/staff/properties','/staff/usage','/workspace','/workspace/ai','/workspace/billing','/workspace/team','/workspace/keys','/workspace/offboarding']){
    await page.goto(path);await expect(page.getByRole('button',{name:'Tải lại',exact:true})).toBeVisible();
    await expect(page.getByRole('heading',{name:'Trang chưa thể hiển thị'})).toHaveCount(0);
  }
  await page.route('**/api/hm/workspace/onboarding',route=>route.fulfill({status:503,json:{}}));
  await page.goto('/onboarding');await expect(page.getByRole('button',{name:'Thử tải lại',exact:true})).toBeVisible();
});

test('operator MFA retains one-time recovery codes when subsequent permissions read fails',async({page})=>{
  await fixtures(page);
  await page.route('**/api/hm/auth/login',route=>route.fulfill({json:{mfa_required:true,challenge:'synthetic-challenge'}}));
  await page.route('**/api/hm/auth/mfa/verify',route=>route.fulfill({json:{recovery_codes:['synthetic-one-time-only']}}));
  await page.route('**/api/hm/platform/tenants',route=>route.fulfill({status:503,json:{}}));
  await page.goto('/platform/login');
  await page.getByLabel('Email hoặc tên đăng nhập').fill('synthetic');
  await page.getByLabel('Mật khẩu',{exact:true}).fill('synthetic-password');
  await page.getByRole('button',{name:'Đăng nhập',exact:true}).click();
  await page.getByLabel('Mã xác thực',{exact:true}).fill('123456');
  await page.getByRole('button',{name:'Xác thực',exact:true}).click();
  await expect(page.getByText('synthetic-one-time-only',{exact:true})).toBeVisible();
});

async function saleFixture(page) {
  const actor={id:'synthetic-sale',role:'SALE',tenant_mode:true,membership_id:'m',membership_role:'SALE',sales_capability:true,memberships:[],permissions:{sales:true}};
  await fixtures(page,actor);
  await page.addInitScript(()=>{window.EventSource=class {addEventListener(){} close(){}};});
  const meta=id=>({id,assigned_sale:'synthetic-sale',status:'OPEN',version:1,ticket_version:1,last_message_seq:1});
  await page.route('**/api/hm/sale/conversations?*',route=>route.fulfill({json:{conversations:[meta('thread-a'),meta('thread-b')],next_offset:null,total:2}}));
  await page.route('**/api/hm/conversations/*',route=>route.fulfill({json:meta(new URL(route.request().url()).pathname.split('/').at(-1))}));
  await page.route('**/api/hm/conversations/*/messages',route=>route.fulfill({json:{messages:[],next_before_seq:null}}));
}

// Confirmed-analysis UI was superseded by the restored automatic sales flow.
// Its backend admission invariants remain integration-tested; sales UI coverage
// lives in sales-legacy-ai.spec.js and staff-chat-layout.spec.js.

test('staff drafts stay with their thread and a late message read cannot enter another conversation',async({page})=>{
  await saleFixture(page);let release;let delayed=false;
  await page.route('**/api/hm/conversations/thread-a/messages',async route=>{
    if(delayed){await new Promise(resolve=>{release=resolve;});}
    return route.fulfill({json:{messages:delayed?[{id:'late-a',seq:1,sender_role:'CUSTOMER',kind:'TEXT',text:'PRIVATE THREAD A'}]:[],next_before_seq:null}});
  });
  await page.goto('/staff/chat');await page.getByRole('button',{name:/#thread-a/}).click();
  await page.getByLabel('Tin nhắn cho khách hàng').fill('Bản nháp riêng của A 🏡');
  await page.getByRole('button',{name:/#thread-b/}).click();
  await expect(page.getByLabel('Tin nhắn cho khách hàng')).toHaveValue('');
  await page.getByLabel('Tin nhắn cho khách hàng').fill('Bản nháp riêng của B');
  delayed=true;await page.getByRole('button',{name:/#thread-a/}).click();
  await expect.poll(()=>!!release).toBe(true);
  await page.getByRole('button',{name:/#thread-b/}).click();release();
  await expect(page.getByLabel('Tin nhắn cho khách hàng')).toHaveValue('Bản nháp riêng của B');
  await expect(page.getByText('PRIVATE THREAD A')).toHaveCount(0);
});
