import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
const plans=JSON.parse(readFileSync(new URL('../lib/subscription-plans.json',import.meta.url),'utf8'));

// Exercise the real payment API; isolate account SQL from the browser servers.
test.beforeEach(async({page})=>{
  await page.route('**/api/hm/auth/me', route=>route.fulfill({status:401,json:{detail:'Sign in again'}}));
  const setups=new Map();
  await page.route('**/api/payment-demo/orders/**',async route=>{
    const url=new URL(route.request().url());
    const orderId=url.pathname.split('/')[4];
    if(url.pathname.endsWith('/account')){
      const {username}=route.request().postDataJSON();
      setups.set(orderId,{username});
      const response=await page.request.get(url.origin+`/api/payment-demo/orders/${orderId}`);
      return route.fulfill({json:{...await response.json(),account_setup:{username}}});
    }
    const response=await route.fetch();
    if(!response.ok())return route.fulfill({response});
    const order=await response.json();
    const setup=setups.get(orderId);
    if(setup){
      order.account_setup=setup;
      if(order.status==='PAID')order.account={id:'browser-admin-'+orderId,username:setup.username,role:'ADMIN'};
    }
    return route.fulfill({response,json:order});
  });
});

async function prepareAccount(page){
  await page.getByLabel('Tên đăng nhập',{exact:true}).fill('payment.buyer');
  await page.getByLabel('Mật khẩu',{exact:true}).fill('a-long-enough-password');
  await page.getByRole('button',{name:'Lưu tài khoản và tiếp tục',exact:true}).click();
}


async function confirmQR(page){
  await expect(page.getByRole('img',{name:'Mã QR thanh toán'})).toBeVisible();
  await expect(page.getByRole('timer')).toContainText('Mã hết hạn sau');
  const href=await page.getByRole('link',{name:'Mở trang thanh toán'}).getAttribute('href');
  const phone=await page.context().newPage();
  await phone.goto(href);
  await expect(phone.getByRole('heading',{name:'Xác nhận thanh toán'})).toBeVisible();
  await phone.getByRole('button',{name:'Xác nhận thanh toán',exact:true}).click();
  await expect(phone.getByRole('heading',{name:'Thanh toán thành công'})).toBeVisible();
  await phone.close();
  await expect(page.getByRole('heading',{name:'Thanh toán thành công',exact:true})).toBeVisible({timeout:12000});
}

test('QR checkout fits mobile and expired confirmation is disabled',async({page})=>{
  await page.setViewportSize({width:375,height:900});
  await page.goto('/demo/payment');
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await prepareAccount(page);
  await page.getByRole('button',{name:'Thanh toán qua VNPay'}).click();
  await expect(page.getByRole('img',{name:'Mã QR thanh toán'})).toBeVisible();
  await expect(page.locator('body')).not.toContainText(/mô phỏng|demo|thử nghiệm/i);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({path:'../outputs/payment-qr-mobile.png',fullPage:true});
  const href=await page.getByRole('link',{name:'Mở trang thanh toán'}).getAttribute('href');
  const phone=await page.context().newPage();
  await phone.route('**/api/payment-demo/qr/status',async route=>{
    const response=await route.fetch(),body=await response.json();
    return route.fulfill({json:{...body,expires_at:body.server_time+1}});
  });
  await phone.goto(href);
  await expect(phone.getByRole('timer')).toContainText('Mã thanh toán đã hết hạn');
  await expect(phone.getByRole('button',{name:'Xác nhận thanh toán',exact:true})).toBeDisabled();
  await phone.close();
});


for (const width of [1440, 375]) test(`persistent payment journey at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  await page.goto('/demo/payment');
  await expect(page.locator('.payment-demo-note')).toHaveCount(0);
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await prepareAccount(page);
  await page.getByRole('button',{name:'Thanh toán qua VNPay'}).click();
  await page.getByRole('button',{name:'Hủy thanh toán',exact:true}).click();
  await page.getByRole('button',{name:'Thử thanh toán lại'}).click();
  await confirmQR(page);
  await expect(page.getByRole('heading',{name:'Thanh toán thành công',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Tài khoản Admin đã được tạo'})).toBeVisible();
  await page.getByRole('button',{name:'Kích hoạt dịch vụ'}).click();
  await expect(page.getByRole('heading',{name:'Dịch vụ đã kích hoạt'})).toBeVisible();
  await page.reload();
  await page.getByRole('button',{name:'Xem đơn hàng',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Dịch vụ đã kích hoạt'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.evaluate(()=>window.scrollTo(0,0));
  await page.screenshot({path:`../outputs/payment-${width}.png`,fullPage:true});
});

test('prepayment credentials recover from conflict and create the account only after success',async({page})=>{
  await page.goto('/demo/payment');
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await expect(page.getByRole('heading',{name:'Thiết lập tài khoản Admin'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Thanh toán qua VNPay'})).toBeDisabled();
  await page.route('**/api/payment-demo/orders/*/account',async route=>{
    await route.fulfill({status:409,json:{detail:'Tên đăng nhập đã tồn tại. Chọn tên khác.'}});
  },{times:1});
  await prepareAccount(page);
  await expect(page.locator('.payment-demo').getByRole('alert')).toContainText('Tên đăng nhập đã tồn tại');
  await expect(page.getByLabel('Tên đăng nhập',{exact:true})).toHaveValue('payment.buyer');
  await page.getByRole('button',{name:'Lưu tài khoản và tiếp tục',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Tài khoản Admin đã được tạo'})).toHaveCount(0);
  await page.getByRole('button',{name:'Thanh toán qua VNPay'}).click();
  await confirmQR(page);
  await expect(page.getByRole('heading',{name:'Tài khoản Admin đã được tạo'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Thiết lập tài khoản Admin'})).toHaveCount(0);
  await expect(page.getByRole('link',{name:'Đăng nhập trang quản trị'})).toHaveAttribute('href','/staff/login');
});

for(const width of [1440,375]) test(`four plan pricing and preselection at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  await page.goto('/pricing');
  for(const plan of plans)await expect(page.getByRole('heading',{name:plan.name,exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({path:`../outputs/pricing-${width}.png`,fullPage:true});
  await page.getByRole('link',{name:'Trải nghiệm gói Pro',exact:true}).click();
  await expect(page.getByRole('radio',{name:'Chọn Pro'})).toBeChecked();
  await page.getByRole('radio',{name:'Chọn Business'}).check();
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await expect(page.locator('.payment-details')).toContainText('Business');
  await expect(page.locator('.payment-details')).toContainText('12.000.000');
});

for(const plan of plans) test(`checkout and activate ${plan.name}`,async({page})=>{
  await page.goto(`/demo/payment?plan=${encodeURIComponent(plan.id)}`);
  await expect(page.getByRole('radio',{name:`Chọn ${plan.name}`})).toBeChecked();
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await expect(page.locator('.payment-details')).toContainText(plan.name);
  await prepareAccount(page);
  await page.getByRole('button',{name:'Thanh toán qua VNPay'}).click();
  await confirmQR(page);
  await page.getByRole('button',{name:'Kích hoạt dịch vụ'}).click();
  await expect(page.locator('.payment-success').filter({has:page.getByRole('heading',{name:'Dịch vụ đã kích hoạt'})})).toContainText(plan.actions.toLocaleString('vi-VN'));
});


test('public agency setup collects a unique route before payment',async({page})=>{
  await page.route('**/api/payment-demo',async route=>{
    const response=await route.fetch();
    return route.fulfill({response,json:{...await response.json(),agency_setup_required:true}});
  });
  await page.goto('/demo/payment');
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await page.getByLabel('Tên đại lý',{exact:true}).fill('New One');
  await page.getByLabel('Đường dẫn đại lý',{exact:true}).fill('Team1');
  await expect(page.locator('.payment-account')).toContainText('/agencies/team1');
  await expect(page.getByLabel('Đường dẫn đại lý',{exact:true})).toHaveValue('team1');
  expect(await page.getByLabel('Đường dẫn đại lý',{exact:true}).evaluate(e=>{e.value='bad/slug';const valid=e.checkValidity();e.value='team1';return valid;})).toBe(false);
  const posted=page.waitForRequest(r=>r.url().endsWith('/account'));
  await prepareAccount(page);
  expect((await posted).postDataJSON()).toMatchObject({agency_name:'New One',agency_slug:'team1'});
  await expect(page.getByRole('button',{name:'Thanh toán qua VNPay'})).toBeEnabled();
});

test('workspace checkout keeps its workspace and skips new account setup',async({page})=>{
  await page.route('**/api/hm/auth/me',route=>route.fulfill({json:{tenant_mode:true,membership_id:'member-one'}}));
  let order=null;
  await page.route('**/api/hm/workspace/billing/payment-experience**',async route=>{
    const request=route.request(),url=new URL(request.url());
    if(request.method()==='GET' && !url.pathname.includes('/orders')) return route.fulfill({json:{plans,plan:plans[1],orders:order?[order]:[],account_setup_available:false,workspace:{id:'workspace-one',name:'Existing Agency'}}});
    if(url.pathname.endsWith('/orders'))order={...plans[1],id:'workspace-order',amount_vnd:plans[1].first_price_vnd,status:'PENDING',attempts:[],workspace_id:'workspace-one'};
    if(url.pathname.endsWith('/checkout'))order.attempts=[{id:'attempt-one',status:'PENDING',expires_at:2000000000,qr:{url:'http://127.0.0.1:3018/payment/scan#token='+ 'a'.repeat(43),image:'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4=',recipient:'HomeMatch',reference:'HM123',amount_vnd:order.amount_vnd}}];
    if(url.pathname.endsWith('/result'))order={...order,status:'PAID',receipt:{id:'receipt-one',paid_at:1900000000}};
    return route.fulfill({json:order});
  });
  await page.context().route('**/api/payment-demo/qr/*',route=>{
    if(route.request().url().endsWith('/confirm'))order={...order,status:'PAID',receipt:{id:'receipt-one',paid_at:1900000000}};
    return route.fulfill({json:{status:order.status,amount_vnd:order.amount_vnd,plan:order.name,recipient:'HomeMatch',reference:'HM123',expires_at:2000000000}});
  });
  await page.goto('/demo/payment?scope=workspace');
  await expect(page.locator('.payment-demo')).toContainText('Existing Agency');
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await expect(page.getByLabel('Tên đăng nhập',{exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Thanh toán qua VNPay'}).click();
  await confirmQR(page);
  await expect(page.getByRole('link',{name:'Quay lại Thanh toán trong workspace'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Tài khoản Admin đã được tạo'})).toHaveCount(0);
});


for(const width of [1440,375]) test(`refresh and repeated create reuse one order at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  await page.goto('/demo/payment');
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  const id=await page.locator('.payment-details dd').nth(1).innerText();
  for(let index=0;index<2;index++){
    await page.reload();
    await expect(page.locator('.payment-details')).toContainText(id);
    await expect(page.getByRole('button',{name:'Tạo đơn và tiếp tục'})).toHaveCount(0);
    await page.getByRole('button',{name:'Về danh sách đơn',exact:true}).click();
    await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
    await expect(page.locator('.payment-details')).toContainText(id);
    await expect(page.locator('aside .payment-history > li')).toHaveCount(1);
  }
  await page.getByRole('button',{name:'Về danh sách đơn',exact:true}).click();
  await page.getByRole('radio',{name:'Chọn Starter'}).check();
  await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();
  await expect(page.locator('.payment-details')).toContainText(id);
  await expect(page.locator('.payment-details')).toContainText('Starter');
  await expect(page.locator('aside .payment-history > li')).toHaveCount(1);
  await expect(page.getByRole('button',{name:'Thanh toán qua VNPay',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Thanh toán qua VNPay mô phỏng',exact:true})).toHaveCount(0);
});
