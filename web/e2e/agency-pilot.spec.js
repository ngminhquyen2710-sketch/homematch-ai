import { test, expect } from '@playwright/test';

// Browser interaction fixtures complement real PostgreSQL/API tests. They do
// not attest bank settlement, provider quality or a deployed paid pilot.
const usage = { shared:{granted:1000,used:12,reserved:1,available:987}, personal:{cap:50,used:2,reserved:1},
  resets_at:'2026-11-05T00:00:00Z',server_time:'2026-10-05T00:00:00Z',blocking_reason:null };
const workspace = {tenant:{name:'Synthetic agency',environment:'SANDBOX',state:'ACTIVE'},membership:{role:'OWNER'},
  permissions:{team_read:true,key_manage:true,ai_manage:true,billing_manage:true},usage,
  counts:{listings:1,memberships:1,api_keys:0},capacity:{listings:1000,memberships:10,api_keys:5}};

async function setup(page, tours=['admin','developer']) {
  let progress = [];
  const writes = [];
  await page.route('**/api/hm/**', async route => {
    const request=route.request();
    const path=new URL(request.url()).pathname.replace('/api/hm','');
    let data={items:[]};
    if(path==='/auth/me') data={id:'synthetic-owner',username:'synthetic-owner',role:'ADMIN',membership_role:'OWNER',membership_id:'synthetic-membership',tenant_name:'Synthetic agency',tenant_mode:true,permissions:workspace.permissions,memberships:[{id:'synthetic-membership',name:'Synthetic agency',role:'OWNER'}]};
    if(path==='/workspace') data=workspace;
    if(path==='/workspace/onboarding') data={tour_version:1,applicable_tours:tours,progress,
      checklist:{verified_owner:true,finance_visible:true,payment_received:false,readiness:null,optional_training_only:true}};
    if(path.startsWith('/workspace/onboarding/') && request.method()==='PATCH') {
      const body=request.postDataJSON(); writes.push({path,body});
      data={...body,tour:path.split('/').at(-1),revision:body.revision+1};
      progress=[...progress.filter(p=>p.tour!==data.tour),data];
    }
    if(path==='/workspace/api-keys' && request.method()==='POST') {
      writes.push({path,body:request.postDataJSON()});data={key:'hm_sbx_SYNTHETIC_SHOW_ONCE'};
    }
    if(path==='/workspace/billing') data={billing_role:'OWNER',server_time:'2026-10-05T00:00:00Z',plans:[],packs:[],invoices:[],receipts:[],
      subscription:{state:'ACTIVE',version:1},terms:[{ends_at:'2026-11-05T00:00:00Z',manual_until:'2026-11-12T00:00:00Z',read_until:'2026-12-05T00:00:00Z',delete_after:'2027-01-04T00:00:00Z'}]};
    if(path==='/workspace/closure') {writes.push({path,body:request.postDataJSON()});data={cancel_at_term_end:true};}
    await route.fulfill({json:data});
  });
  return writes;
}

test('commercial pages explain the real offer and keep contact inactive', async ({page,request}) => {
  await setup(page);
  await page.goto('/for-agencies');
  await expect(page.getByRole('heading',{level:1})).toBeVisible();
  await expect(page.getByText('Sẽ cập nhật', {exact:false}).first()).toBeVisible();
  await expect(page.locator('a[href^="mailto:"]')).toHaveCount(0);
  await page.goto('/pricing');
  await expect(page.getByText(/2\.000\.000/).first()).toBeVisible();
  await page.goto('/developers');
  const contract=await request.get('/contracts/homematch-v1.openapi.json');
  expect(contract.ok()).toBe(true);
  const schema=await contract.json();
  expect(Object.keys(schema.paths).every(p=>p.startsWith('/api/public/v1/'))).toBe(true);
  expect(JSON.stringify(schema)).not.toContain('password');
  await expect(page.getByRole('link',{name:'Tải mã mẫu Python'})).toHaveAttribute('href','/examples/pilot_client.py');
  expect((await request.get('/examples/pilot_client.py')).ok()).toBe(true);
  await page.goto('/demo');
  await expect(page.getByRole('link',{name:/demo bất động sản|catalog|Kho/i}).first()).toBeVisible();
});

test('system introduction leads to role guides and API reference on mobile', async ({page}) => {
  const writes = await setup(page);
  await page.setViewportSize({width:375,height:812});
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.goto('/for-agencies');
  await expect(page.getByRole('heading',{name:'HomeMatch là gì?'})).toBeVisible();
  const start=page.getByRole('link',{name:'Bắt đầu với tài liệu hệ thống'});
  await start.focus();
  await start.press('Enter');
  await expect(page).toHaveURL(/\/docs$/);
  await expect(page.getByRole('heading',{name:'Tài liệu sử dụng HomeMatch',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Chủ đại lý và quản trị'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Chuyên viên trong demo tham chiếu'})).toBeVisible();
  await page.getByRole('button',{name:/Mục lục tài liệu/}).click();
  const topics=page.getByRole('navigation',{name:'Điều hướng hướng dẫn'});
  await topics.getByRole('link',{name:'Chuyên viên',exact:true}).click();
  await expect(page).toHaveURL(/\/docs\/chuyen-vien$/);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.goto('/developers');
  // Trực tiếp mở developers vì liên kết API đã được ẩn khỏi giao diện
  await expect(page.getByRole('heading',{name:'Tích hợp từ backend đại lý',exact:true})).toBeVisible();
  await page.getByRole('link',{name:'Đọc hướng dẫn bắt đầu',exact:true}).click();
  await expect(page).toHaveURL(/\/docs#bat-dau$/);
  expect(writes).toEqual([]);
});

test('keyboard skip resume back restart and completion never activate a term', async ({page}) => {
  const writes=await setup(page);
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.setViewportSize({width:390,height:844});
  await page.goto('/onboarding');
  const admin=page.getByRole('heading',{name:'Hướng dẫn quản lý'}).locator('..');
  await admin.getByRole('button',{name:'Mở hướng dẫn',exact:true}).focus();
  await page.keyboard.press('Enter');
  await expect(admin.getByRole('heading',{level:3})).toBeFocused();
  await admin.getByRole('button',{name:'Tiếp theo',exact:true}).click();
  await admin.getByRole('button',{name:'Bỏ qua và lưu'}).click();
  await expect(admin.getByRole('button',{name:'Tiếp tục / xem lại'})).toBeFocused();
  await page.reload();
  await admin.getByRole('button',{name:'Tiếp tục / xem lại'}).click();
  await expect(admin.getByRole('heading',{level:3})).toContainText('2.');
  await admin.getByRole('button',{name:'Quay lại',exact:true}).click();
  for(let i=0;i<3;i++) await admin.getByRole('button',{name:'Tiếp theo',exact:true}).click();
  await admin.getByRole('button',{name:'Hoàn thành hướng dẫn',exact:true}).click();
  await expect(admin).toContainText('Không kích hoạt kỳ hoặc cấp action');
  await admin.getByRole('button',{name:'Bắt đầu lại',exact:true}).click();
  expect(writes.every(w=>w.path.startsWith('/workspace/onboarding/'))).toBe(true);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('key secret appears once and stays out of browser storage', async ({page}) => {
  const writes=await setup(page);
  await page.goto('/workspace/keys');
  const form=page.getByRole('heading',{name:'Tạo khóa với quyền tối thiểu'}).locator('..');
  await form.getByLabel('Tên khóa',{exact:true}).fill('Synthetic sandbox');
  await form.getByLabel('Hết hạn (giờ máy của bạn; tối đa một năm)').fill('2026-11-01T12:00');
  await form.getByLabel('Mật khẩu hiện tại',{exact:true}).fill('synthetic-password');
  await form.getByRole('button',{name:'Tạo khóa',exact:true}).click();
  await expect(page.getByText('hm_sbx_SYNTHETIC_SHOW_ONCE',{exact:true})).toBeVisible();
  expect(writes[0].body.scopes).toEqual(['inventory:read','search:read']);
  await expect(form.getByLabel('Mật khẩu hiện tại',{exact:true})).toHaveValue('');
  expect(await page.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage}))).not.toContain('hm_sbx');
  await page.getByRole('button',{name:'Đã lưu — ẩn bí mật'}).click();
  await expect(page.getByText('hm_sbx_SYNTHETIC_SHOW_ONCE',{exact:true})).toHaveCount(0);
});

test('closure requires deliberate confirmation and sends current version', async ({page}) => {
  const writes=await setup(page);
  await page.goto('/workspace/offboarding');
  const button=page.getByRole('button',{name:'Hủy gia hạn và xem lộ trình đóng dịch vụ'});
  await expect(button).toBeDisabled();
  await page.getByLabel('Mật khẩu xác nhận').fill('synthetic-password');
  await page.getByLabel('Lý do yêu cầu').fill('Synthetic cancellation exercise');
  await page.getByRole('checkbox',{name:'Tôi muốn hủy các lần gia hạn tương lai.'}).check();
  await button.click();
  await expect(page.getByRole('status').filter({hasText:'Đã hủy gia hạn tự động. Chu kỳ dịch vụ đã thanh toán vẫn duy trì đầy đủ quyền lợi.'})).toBeVisible();
  expect(writes[0].body.version).toBe(1);
  await expect(page.getByLabel('Mật khẩu xác nhận')).toHaveValue('');
});
