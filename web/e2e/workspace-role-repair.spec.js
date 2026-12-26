import { test, expect } from '@playwright/test';

const tenant = '10800000-0000-4000-8000-000000000002';
const membership = '10800000-0000-4000-8000-000000000012';
const permissions = { team_read:true,team_write:true,invite:true,key_manage:true,ai_manage:true,billing_manage:true,sales:true };
const owner = {id:'owner-a',username:'owner@synthetic.invalid',role:'ADMIN',tenant_mode:true,
  membership_id:membership,membership_role:'OWNER',tenant_id:tenant,tenant_name:'Synthetic agency',
  sales_capability:true,permissions,platform_roles:[],memberships:[{id:membership,tenant_id:tenant,name:'Synthetic agency',role:'OWNER'}]};
const usage = {shared:{granted:100,used:2,reserved:0,available:98},personal:{cap:20,used:2,reserved:0},resets_at:'2026-11-05T00:00:00Z'};
async function setup(page, actor=owner) {
  const requests=[];
  await page.route('**/api/hm/**', async route => {
    const path=new URL(route.request().url()).pathname.replace('/api/hm','');
    requests.push(path);
    let data={items:[],total:0,next_offset:null};
    if(path==='/auth/me') data=actor;
    if(path==='/auth/workspace') {
      const selected=actor.memberships.find(m=>m.id===route.request().postDataJSON().membership_id);
      actor={...actor,membership_id:selected.id,membership_role:selected.role,role:selected.role==='SALE'?'SALE':'ADMIN',
        tenant_name:selected.name,tenant_id:selected.tenant_id,permissions:selected.role==='SALE'?{sales:true}:permissions,sales_capability:true};
      data=actor;
    }
    if(path==='/workspace') data={tenant:{name:actor.tenant_name,environment:'SANDBOX',state:'ACTIVE'},membership:{role:actor.membership_role},permissions:actor.permissions,usage,counts:{listings:2,memberships:2,api_keys:1},capacity:{listings:100,memberships:10,api_keys:5}};
    if(path==='/workspace/usage') data=usage;
    if(path==='/workspace/team') data={items:[],invitations:[],can_write:actor.permissions?.team_write,self_id:actor.membership_id};
    if(path==='/workspace/ai-policy') data={version:1,enabled:true,allowed_project_ids:[],preset_version:'synthetic'};
    if(path==='/workspace/ai-bounds') data={approved_presets:['synthetic'],max_input_characters:1000};
    if(path==='/workspace/ai-dashboard') data={days:30,server_time:'2026-10-07T00:00:00Z',environment:'SANDBOX',billing_manage:true,balance:usage.shared,term_ends_at:usage.resets_at,policy:{version:1,enabled:true,automatic_analysis:false,preset_version:'synthetic'},bounds:{approved_presets:['synthetic'],max_input_characters:1000,automatic_allowed:false},totals:{credits:2,completed:2,pending:0,released:0},daily:[],features:[],actors:[],grants:[],history:[]};
    await route.fulfill({json:data});
  });
  return requests;
}

test('one agency shell connects operations and service, with canonical member and AI pages', async ({page}) => {
  const requests=await setup(page);
  await page.goto('/workspace');
  await expect(page.getByRole('navigation',{name:'Vận hành',exact:true})).toBeVisible();
  await expect(page.getByRole('navigation',{name:'Dịch vụ đại lý',exact:true})).toBeVisible();
  await expect(page.getByLabel('Đại lý hiện hành')).toHaveValue(membership);
  await expect(page.locator('aside')).toHaveCount(1);
  await page.goto('/staff/accounts');
  await expect(page).toHaveURL(/\/workspace\/team$/);
  await expect(page.getByRole('heading',{name:'Đội ngũ quản lý'})).toBeVisible();
  expect(requests).not.toContain('/staff/accounts');
  await page.goto('/staff/ai-assistant');
  await expect(page).toHaveURL(/\/workspace\/ai$/);
  await expect(page.getByRole('heading',{name:'Quản lý AI',exact:true})).toBeVisible();
  expect(requests).not.toContain('/staff/ai/settings');
  await expect(page.getByRole('link',{name:'Chat tư vấn',exact:true})).toBeVisible();
  await page.screenshot({path:'../data/agency-role-repair-desktop.png',fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:/Điều hướng/}).click();
  await expect(page.getByRole('link',{name:'Chat tư vấn',exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({path:'../data/agency-role-repair-mobile.png',fullPage:true});
});

test('Sale receives chat without credit management or administration', async ({page}) => {
  await setup(page,{...owner,role:'SALE',membership_role:'SALE',permissions:{sales:true},memberships:[{...owner.memberships[0],role:'SALE'}]});
  await page.goto('/workspace');
  await expect(page.getByRole('link',{name:'Chat tư vấn',exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:'Số dư sử dụng',exact:true})).toHaveCount(0);
  for(const name of ['Đội ngũ','Khóa API','Thanh toán','Xuất và kết thúc']) await expect(page.getByRole('link',{name,exact:true})).toHaveCount(0);
  await page.goto('/staff/usage');
  await expect(page).toHaveURL(/\/staff\/usage$/);
  await expect(page.locator('aside')).toHaveCount(1);
  await expect(page.getByText(/Bạn sẽ nhận thông báo trong cuộc trò chuyện/)).toBeVisible();
});

test('multi-agency identity must select a membership before operations render', async ({page}) => {
  await setup(page,{...owner,membership_id:null,membership_role:null,permissions:{},tenant_name:null,workspace_selection_required:true,
    memberships:[...owner.memberships,{id:'10800000-0000-4000-8000-000000000013',tenant_id:'10800000-0000-4000-8000-000000000003',name:'Second agency',role:'SALE'}]});
  await page.goto('/staff/login');
  await expect(page).toHaveURL(/\/workspace\/select$/);
  await expect(page.getByRole('heading',{name:'Chọn đại lý',exact:true})).toBeVisible();
  await expect(page.getByLabel('Đại lý hiện hành')).toHaveValue('');
  await expect(page.getByRole('link',{name:'Đội ngũ',exact:true})).toHaveCount(0);
  await page.getByLabel('Đại lý hiện hành').selectOption('10800000-0000-4000-8000-000000000013');
  await expect(page).toHaveURL(/\/staff\/chat$/);
  await expect(page.getByLabel('Đại lý hiện hành')).toHaveValue('10800000-0000-4000-8000-000000000013');
  await expect(page.getByRole('link',{name:'Đội ngũ',exact:true})).toHaveCount(0);
  await page.getByLabel('Đại lý hiện hành').selectOption(membership);
  await expect(page).toHaveURL(/\/workspace$/);
  await expect(page.getByRole('link',{name:'Đội ngũ',exact:true})).toBeVisible();
});

test('OPERATOR login opens platform and public workspace action uses its platform destination', async ({page}) => {
  await setup(page,{...owner,membership_id:null,membership_role:null,permissions:{},memberships:[],platform_roles:['OPERATOR']});
  await page.goto('/staff/login');
  await expect(page).toHaveURL(/\/platform$/);
  await page.goto('/agency');
  await expect(page.getByRole('link',{name:'Mở bảng điều khiển',exact:true}).first()).toHaveAttribute('href','/platform');
  await expect(page.getByRole('link',{name:/Mở workspace/})).toHaveCount(0);
});

test('DEV selects agency before diagnostic requests and scopes detail and export', async ({page}) => {
  const diagnosticRequests=[];
  await page.route('**/api/hm/**',async route=>{
    const url=new URL(route.request().url());
    const path=url.pathname.replace('/api/hm','');
    let data={items:[]};
    if(path==='/auth/me') data={...owner,role:'DEV',membership_id:null,platform_roles:['DEV'],memberships:[]};
    else if(path==='/dev/ai/scopes') data={tenant_mode:true,items:[{id:tenant,name:'Synthetic agency',environment:'SANDBOX'}]};
    else if(path.startsWith('/dev/ai/')) {
      diagnosticRequests.push(url);
      if(path==='/dev/ai/overview') data={counts:{runs:0},attempts:{attempts:0},metrics:{},events:[],trend:[],collection:{}};
      if(path==='/dev/ai/traces') data={items:[{id:'a'.repeat(32),service:'synthetic',operation:'scope-check',outcome:'COMPLETED',started_at:new Date().toISOString()}]};
      if(path.startsWith('/dev/ai/traces/')) data={trace:{id:'a'.repeat(32),service:'synthetic',outcome:'COMPLETED',attributes:{}},spans:[],attempts:[],feedback:[]};
    }
    await route.fulfill({json:data});
  });
  await page.goto('/dev/ai-logs');
  await expect(page.getByLabel('Đại lý chẩn đoán')).toBeVisible();
  expect(diagnosticRequests).toHaveLength(0);
  await page.getByLabel('Đại lý chẩn đoán').selectOption(tenant);
  await expect.poll(()=>diagnosticRequests.length).toBeGreaterThan(0);
  await page.getByRole('button',{name:'Traces',exact:true}).click();
  await page.getByRole('button',{name:'a'.repeat(12)+'…',exact:true}).click();
  await expect.poll(()=>diagnosticRequests.some(url=>url.pathname.endsWith('/'+'a'.repeat(32)))).toBe(true);
  await page.getByRole('button',{name:'Xuất JSONL',exact:true}).click();
  await expect.poll(()=>diagnosticRequests.some(url=>url.pathname.endsWith('/export'))).toBe(true);
  expect(diagnosticRequests.every(url=>url.searchParams.get('tenant_id')===tenant)).toBe(true);
});
