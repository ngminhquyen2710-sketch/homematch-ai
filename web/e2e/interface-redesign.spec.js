import { test, expect } from '@playwright/test';
process.env.PW_TEST_SCREENSHOT_NO_FONTS_READY = '1';

const owner={id:'synthetic',username:'Synthetic owner',role:'ADMIN',tenant_mode:true,
  membership_id:'synthetic-membership',membership_role:'OWNER',tenant_id:'synthetic-tenant',tenant_name:'Synthetic agency',
  sales_capability:true,permissions:{team_read:true,team_write:true,key_manage:true,ai_manage:true,billing_manage:true,sales:true},platform_roles:[],memberships:[]};
const usage={shared:{granted:1000,used:12,reserved:1,available:987},personal:{cap:50,used:2,reserved:1},resets_at:'2026-11-05T00:00:00Z',server_time:'2026-10-05T00:00:00Z'};
async function mock(page,{actor=null,discoveryError=false}={}) {
  const writes=[];
  await page.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1' ? route.continue() : route.abort());
  await page.route('**/api/hm/**',async route=>{
    const request=route.request(),path=new URL(request.url()).pathname.replace('/api/hm','');
    let status=200,data={items:[],total:0,next_offset:null};
    // Anonymous visit registration accompanies public navigation; track business writes separately.
    if(request.method()!=='GET' && path!=='/customer/visit') writes.push(path);
    if(path==='/auth/me'){status=actor?200:401;data=actor || {detail:'Vui lòng đăng nhập.'};}
    else if(path==='/workspace') {
      status=discoveryError?403:200;
      data=discoveryError?{detail:'Cửa sổ dịch vụ đã kết thúc.'}:{tenant:{name:'Synthetic agency',environment:'SANDBOX',state:'ACTIVE'},membership:{role:'OWNER'},permissions:{team_read:true,key_manage:true,ai_manage:true,billing_manage:true},usage,counts:{listings:1,memberships:2,api_keys:0},capacity:{listings:1000,memberships:10,api_keys:5}};
    } else if(path==='/staff/overview') data={projects:2,properties:5,open:3,closed:1,unassigned:1};
    else if(path==='/platform/tenants') data={items:[]};
    else if(path==='/catalog/projects') data={projects:[]};
    else if(path==='/catalog/filters') data={districts:[]};
    else if(path==='/capabilities') data={customer_ai_enabled:false};
    await route.fulfill({status,json:data});
  });
  return writes;
}
async function fits(page){const overflow=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,elements:[...document.querySelectorAll('body *')].filter(el=>el.getBoundingClientRect().right>innerWidth+1).map(el=>el.className).slice(0,8)}));expect(overflow.scroll,JSON.stringify({url:page.url(),...overflow})).toBeLessThanOrEqual(overflow.width+1);}

test('public journeys keep distinct API and agency navigation with correct active states',async({page})=>{
  const writes=await mock(page);
  await page.goto('/');
  await expect(page.getByRole('heading',{level:1})).toContainText('Từ hội thoại với khách');
  await expect(page.locator('.hm-header-actions').getByRole('link',{name:'Chat chuyên viên',exact:true})).toHaveAttribute('href','/chat');
  await expect(page.locator('.hm-header-actions a')).toHaveText(['Chat chuyên viên ↗','Khu đại lý ↗']);
  const demoNav=page.getByRole('navigation',{name:'Điều hướng chính'});
  for(const name of ['Trang chủ','Căn hộ','Tư vấn trực tuyến','Giới thiệu']) await expect(demoNav.getByRole('link',{name,exact:true})).toBeVisible();
  await expect(demoNav.getByRole('link',{name:'Dự án',exact:true})).toHaveCount(0);
  await expect(demoNav.getByRole('link',{name:'API',exact:true})).toHaveCount(0);
  await page.locator('.hm-header-actions').getByRole('link',{name:'Khu đại lý',exact:true}).click();
  await expect(page).toHaveURL(/\/agency$/);
  await expect(page.getByRole('heading',{level:1})).toContainText('Quyết định có cơ sở');
  const nav=page.getByRole('navigation',{name:'Điều hướng khu đại lý'});
  await expect(nav.getByRole('link',{name:'Tổng quan',exact:true})).toHaveAttribute('aria-current','page');
  await nav.getByRole('link',{name:'Đại lý',exact:true}).click();
  await expect(nav.getByRole('link',{name:'Đại lý',exact:true})).toHaveAttribute('aria-current','page');
  await expect(nav.getByRole('link',{name:'API',exact:true})).toHaveCount(0);
  await expect(page.getByRole('link',{name:'Mở dashboard đại lý →'})).toHaveCount(0);
  await expect(page.locator('.hm-header-actions').getByRole('link',{name:'Đăng nhập',exact:true})).toHaveAttribute('href','/staff/login');
  await nav.getByRole('link',{name:'Hướng dẫn',exact:true}).click();
  await expect(page.getByRole('navigation',{name:'Loại tài liệu'})).toHaveCount(0); await page.goto('/developers');
  await expect(nav.getByRole('link',{name:'Hướng dẫn',exact:true})).toHaveAttribute('aria-current','page');
  await expect(nav).toBeVisible(); // /developers must not be swallowed by /dev.
  await expect(page.getByRole('navigation',{name:'Loại tài liệu'}).getByRole('link',{name:'API',exact:true})).toHaveAttribute('aria-current','page');
  await page.getByRole('navigation',{name:'Điều hướng tài liệu API'}).getByRole('link',{name:'Tin đăng và import'}).click();
  await expect(page.getByRole('heading',{name:'Tin đăng và import',exact:true})).toBeVisible();
  await expect(page.getByRole('code').filter({hasText:'/api/public/v1/properties'}).first()).toBeVisible();
  await expect(page.getByRole('table').first()).toBeVisible();
  await page.locator('.hm-header-actions').getByRole('link',{name:'Về giao diện demo',exact:true}).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(demoNav).toBeVisible();
  expect(writes).toEqual([]);
});

test('mobile navigation switches between mentor demo and agency area',async({page})=>{
  const writes=await mock(page);
  await page.setViewportSize({width:375,height:812});
  await page.goto('/');
  await page.getByRole('button',{name:'Mở menu điều hướng'}).click();
  await expect(page.getByRole('navigation',{name:'Điều hướng chính'}).getByRole('link',{name:'Dự án',exact:true})).toHaveCount(0);
  await page.locator('.hm-header-actions').getByRole('link',{name:'Khu đại lý',exact:true}).click();
  await expect(page).toHaveURL(/\/agency$/);
  await expect(page.getByRole('button',{name:'Mở menu điều hướng'})).toHaveAttribute('aria-expanded','false');
  await page.getByRole('button',{name:'Mở menu điều hướng'}).click();
  await page.getByRole('navigation',{name:'Điều hướng khu đại lý'}).getByRole('link',{name:'Hướng dẫn',exact:true}).click();
  await expect(page.getByRole('navigation',{name:'Loại tài liệu'})).toHaveCount(0);
  await page.goto('/developers');
  await expect(page).toHaveURL(/\/developers$/);
  await page.getByRole('button',{name:'Mở menu điều hướng'}).click();
  await page.locator('.hm-header-actions').getByRole('link',{name:'Về giao diện demo',exact:true}).click();
  await expect(page).toHaveURL(/\/$/);
  await fits(page);
  await page.setViewportSize({width:1024,height:900});
  await fits(page);
  await expect(page.getByRole('navigation',{name:'Điều hướng chính'}).getByRole('link',{name:'Dự án',exact:true})).toHaveCount(0);
  await page.goto('/agency');
  await fits(page);
  expect(writes).toEqual([]);
});

test('mobile guides expose article navigation, search and separate API reference',async({page})=>{
  const writes=await mock(page);
  await page.setViewportSize({width:375,height:812});
  await page.goto('/docs');
  await page.getByRole('button',{name:/Mục lục tài liệu/}).click();
  await page.getByLabel('Tìm chủ đề').fill('Thanh toán');
  const nav=page.getByRole('navigation',{name:'Điều hướng hướng dẫn'});
  await expect(nav.getByRole('link',{name:'Chủ đại lý và quản trị'})).toHaveCount(0);
  await nav.getByRole('link',{name:'Thanh toán và kích hoạt'}).click();
  await expect(page).toHaveURL(/\/docs\/thanh-toan$/);
  await expect(page.getByRole('heading',{level:1})).toHaveText('Thanh toán và kích hoạt');
  await expect(page.getByRole('button',{name:/Mục lục tài liệu/})).toHaveAttribute('aria-expanded','false');
  await fits(page);
  await expect(page.getByRole('navigation',{name:'Loại tài liệu'})).toHaveCount(0);
  await page.goto('/developers');
  await expect(page).toHaveURL(/\/developers$/);
  expect(writes).toEqual([]);
});

test('public restricted links switch between login and verified session',async({page})=>{
  await mock(page);
  for(const path of ['/agency','/for-agencies','/docs','/docs/chu-dai-ly','/docs/chuyen-vien','/developers/authentication']) {
    await page.goto(path);
    await expect(page.locator('a[href^="/workspace"],a[href="/onboarding"],a[href="/staff/chat"],a[href="/staff/usage"]')).toHaveCount(0);
    await expect(page.locator('.hm-header-actions').getByRole('link',{name:'Đăng nhập',exact:true})).toBeVisible();
    await expect(page.locator('.hm-footer a[href="/staff/login"]')).toHaveCount(1);
    if(path==='/docs/chu-dai-ly') {
      await expect(page.locator('.hm-docs-content')).toContainText('Tổng quan dịch vụ hiển thị');
      await expect(page.locator('.hm-docs-content')).toContainText('Đội ngũ: mời');
      await expect(page.locator('.hm-docs-content a[href="/staff/login"]')).toHaveCount(0);
    }
  }
  await expect(page.locator('.hm-docs-content').getByText('Khóa API',{exact:true})).toBeVisible();
  await expect(page.locator('.hm-docs-content').getByRole('link',{name:'Khóa API',exact:true})).toHaveCount(0);
  await page.evaluate(actor=>window.dispatchEvent(new CustomEvent('hm_auth_change',{detail:actor})),owner);
  await expect(page.locator('.hm-header-actions a')).toHaveText(['Về giao diện demo ↗','Mở workspace ↗']);
  await expect(page.locator('.hm-header-actions').getByRole('link',{name:'Mở workspace',exact:true})).toHaveAttribute('href','/workspace');
  await expect(page.getByRole('link',{name:'Quản lý khóa API →',exact:true})).toHaveAttribute('href','/workspace/keys');
  await expect(page.locator('.hm-docs-content').getByRole('link',{name:'Khóa API',exact:true})).toHaveAttribute('href','/workspace/keys');
  await page.evaluate(()=>window.dispatchEvent(new CustomEvent('hm_auth_change',{detail:null})));
  await expect(page.locator('a[href^="/workspace"],a[href="/onboarding"],a[href="/staff/chat"],a[href="/staff/usage"]')).toHaveCount(0);
  await expect(page.locator('.hm-docs-content').getByText('Khóa API',{exact:true})).toBeVisible();
  await expect(page.locator('.hm-header-actions').getByRole('link',{name:'Đăng nhập',exact:true})).toBeVisible();
});

test('workspace presents actual ledger and capacity with responsive navigation',async({page},testInfo)=>{
  const writes=await mock(page,{actor:owner});
  await page.goto('/workspace');
  await expect(page.getByRole('heading',{name:'Synthetic agency',exact:true})).toBeVisible();
  await expect(page.getByText('987',{exact:true})).toBeVisible();
  await expect(page.getByText('2 / 10',{exact:true})).toBeVisible();
  await expect(page.getByRole('navigation',{name:'Dịch vụ đại lý'}).getByRole('link',{name:/Tổng quan/})).toHaveAttribute('aria-current','page');
  await page.screenshot({path:testInfo.outputPath('workspace-desktop.png'),fullPage:true});
  await page.setViewportSize({width:375,height:812});await fits(page);
  await page.screenshot({path:testInfo.outputPath('workspace-mobile.png'),fullPage:true});
  expect(writes).toEqual([]);
});

test('discovery failure retains separately authorized billing and export entry points',async({page})=>{
  await mock(page,{actor:{...owner,permissions:{billing_manage:true}},discoveryError:true});
  await page.goto('/workspace');
  await expect(page.getByRole('alert').filter({hasText:'Cửa sổ dịch vụ'})).toContainText('Cửa sổ dịch vụ đã kết thúc');
  const nav=page.getByRole('navigation',{name:'Dịch vụ đại lý'});
  await expect(nav.getByRole('link',{name:/Thanh toán/})).toBeVisible();
  await expect(nav.getByRole('link',{name:/Xuất và kết thúc/})).toBeVisible();
  await expect(nav.getByRole('link',{name:/Khóa API/})).toHaveCount(0);
});

test('public page families and documentation articles fit desktop and mobile',async({page},testInfo)=>{
  test.setTimeout(90000);
  const writes=await mock(page);
  for(const width of [1440,375]) {
    await page.setViewportSize({width,height:900});
    for(const path of ['/','/about','/agency','/agency/about','/for-agencies','/pricing','/demo','/privacy','/docs','/docs/bat-dau','/docs/chu-dai-ly','/docs/tich-hop','/docs/chuyen-vien','/docs/su-dung','/docs/thanh-toan','/docs/du-lieu','/docs/tro-giup','/developers','/developers/authentication','/developers/inventory','/developers/search','/developers/analysis','/developers/usage','/developers/errors','/demo/explore','/homes','/result','/staff/login','/staff/accept','/staff/reset','/staff/recovery','/staff/owner-claim','/platform/login']) {
      await page.goto(path,{waitUntil:'networkidle'});
      await expect(page.getByRole('heading',{level:1}).first()).toBeVisible();
      if(path==='/privacy') await expect(page.getByText('Phông chữ và biểu tượng được phục vụ từ cùng website.',{exact:false})).toBeVisible();
      await fits(page);
      if(['/','/agency','/for-agencies','/pricing','/docs/bat-dau','/developers/inventory','/demo/explore','/homes','/result','/staff/login','/platform/login'].includes(path)) await page.screenshot({path:testInfo.outputPath(`${path.replaceAll('/','-') || 'home'}-${width}.png`),fullPage:true});
    }
  }
  expect(writes).toEqual([]);
});

test('staff and platform applications use their own navigation shells',async({page},testInfo)=>{
  await mock(page,{actor:{id:'synthetic-admin',username:'Synthetic operator',role:'ADMIN'}});
  await page.goto('/staff');
  await expect(page.getByRole('heading',{name:'Tổng quan',exact:true})).toBeVisible();
  await page.screenshot({path:testInfo.outputPath('staff-desktop.png'),fullPage:true});
  await page.goto('/platform');
  await expect(page.getByRole('navigation',{name:'Vận hành nền tảng'})).toBeVisible();
  await expect(page.getByText('Chưa có đại lý.',{exact:true})).toBeVisible();
  await page.screenshot({path:testInfo.outputPath('platform-desktop.png'),fullPage:true});
  await page.setViewportSize({width:375,height:812});await fits(page);
  await page.screenshot({path:testInfo.outputPath('platform-mobile.png'),fullPage:true});
});

test('restricted page families retain readable recovery states without service mutations',async({page},testInfo)=>{
  test.setTimeout(90000);
  const writes=[];
  let role='ADMIN';
  await page.route('**/api/hm/**',async route=>{
    const request=route.request();
    if(request.method()!=='GET') writes.push(request.url());
    const auth=new URL(request.url()).pathname.endsWith('/auth/me');
    await route.fulfill({status:auth?200:503,json:auth?{...owner,id:'synthetic-user',username:'Synthetic user',role,membership_role:role==='ADMIN'?'OWNER':'SALE',platform_roles:role==='DEV'?['DEV']:[]}:{detail:'Dịch vụ tạm thời không khả dụng. Vui lòng thử lại.'}});
  });
  for(const width of [1440,375]) {
    await page.setViewportSize({width,height:900});
    for(const path of ['/onboarding','/workspace','/workspace/team','/workspace/keys','/workspace/ai','/workspace/billing','/workspace/offboarding','/staff','/staff/projects','/staff/properties','/staff/accounts','/staff/audit','/staff/usage','/staff/ai-assistant','/staff/consultations','/staff/consultations/synthetic/history','/platform','/platform/ai','/platform/maintenance','/platform/tenants/synthetic']) {
      await page.goto(path,{waitUntil:'networkidle'});
      await expect(page.locator('body')).toContainText('Dịch vụ tạm thời không khả dụng');
      await fits(page);
      if(['/workspace/billing','/onboarding'].includes(path)) await page.screenshot({path:testInfo.outputPath(`${path.replaceAll('/','-')}-${width}.png`),fullPage:true});
    }
  }
  for(const [actorRole,path] of [['SALE','/staff/chat'],['DEV','/dev/ai-logs']]) {
    role=actorRole;
    for(const width of [1440,375]) {
      await page.setViewportSize({width,height:900});
      await page.goto(path,{waitUntil:'networkidle'});
      await expect(page.locator('body')).toContainText('Dịch vụ tạm thời không khả dụng');
      await fits(page);
      await page.screenshot({path:testInfo.outputPath(`${actorRole.toLowerCase()}-${width}.png`),fullPage:true});
    }
  }
  expect(writes).toEqual([]);
});
