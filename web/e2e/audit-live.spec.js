import {test,expect} from '@playwright/test';
import {randomUUID} from 'node:crypto';
// Live SQLite/API/Next. route.fetch() forwards the real command; fault injection
// delays/drops its acknowledgment, and never invents a business response.
const key=()=>randomUUID();
const endpoint='/api/payment-demo';
const headers={'X-HomeMatch':'1'};
test.beforeEach(async({page},info)=>{
  const observations=[];
  page.on('console',msg=>{if(['error','warning'].includes(msg.type()))observations.push({kind:msg.type(),text:msg.text()});});
  page.on('pageerror',error=>observations.push({kind:'pageerror',text:error.message}));
  page.on('requestfailed',req=>observations.push({kind:'requestfailed',path:new URL(req.url()).pathname,error:req.failure()?.errorText}));
  page.on('response',res=>{if(res.status()>=400)observations.push({kind:'http',path:new URL(res.url()).pathname,status:res.status()});});
  info._auditObservations=observations;
});
test.afterEach(async({page},info)=>{
  await info.attach('observations',{body:JSON.stringify(info._auditObservations,null,2),contentType:'application/json'});
  await info.attach('DOM',{body:await page.locator('body').ariaSnapshot().catch(()=>''),contentType:'text/plain'});
});
async function post(request,path,body){return request.post(endpoint+path,{headers:{...headers,Origin:new URL(test.info().project.use.baseURL).origin},data:body});}
async function create(page){await page.goto('/demo/payment');await page.getByRole('button',{name:'Tạo đơn và tiếp tục'}).click();await expect(page.getByRole('button',{name:'Thanh toán qua VNPay mô phỏng'})).toBeVisible();return(await(await page.request.get(endpoint)).json()).orders[0];}

test('TC-LIVE-DEMO-ISOLATION: foreign browser and missing cookie cannot read own order',async({page,browser})=>{
  const order=await create(page), other=await browser.newContext();
  try{
    expect((await other.request.get(endpoint+'/orders/'+order.id)).status()).toBe(401);
    await other.request.get(endpoint);
    expect((await other.request.get(endpoint+'/orders/'+order.id)).status()).toBe(404);
    expect((await(await other.request.get(endpoint)).json()).orders).toEqual([]);
    const cookies=await page.context().cookies();
    expect(cookies.find(c=>c.name==='hm_payment_demo')).toMatchObject({httpOnly:true,sameSite:'Strict',path:'/api/payment-demo'});
    expect((await(await page.request.get(endpoint+'/orders/'+order.id)).json()).id).toBe(order.id);
  }finally{await other.close();}
});

test('TC-LIVE-DEMO-LOST-ACK: committed order retries once and survives reload',async({page},info)=>{
  await page.goto('/demo/payment');let saved;const calls=[];
  await page.route('**/api/payment-demo/orders',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    calls.push(route.request().postDataJSON());const response=await route.fetch();
    expect(response.status()).toBe(201);const row=await response.json();
    if(calls.length===1){saved=row;return route.abort('failed');}
    expect(row.id).toBe(saved.id);return route.fulfill({response});
  });
  const createButton=page.getByRole('button',{name:'Tạo đơn và tiếp tục'});
  await createButton.click();await expect(page.getByRole('alert').filter({hasText:'Failed to fetch'})).toBeVisible();
  await page.screenshot({path:info.outputPath('committed-response-lost.png'),fullPage:true});
  await createButton.click();await expect(page.locator('.payment-details')).toContainText(saved.id);
  expect(calls).toHaveLength(2);expect(calls[1]).toEqual(calls[0]);
  await page.reload();await expect(page.getByRole('button',{name:'Xem đơn hàng'})).toHaveCount(1);
  await page.getByRole('button',{name:'Xem đơn hàng'}).click();
  await expect(page.locator('.payment-details')).toContainText(saved.id);
});

test('TC-LIVE-DEMO-SLOW: pending command prevents duplicate click',async({page})=>{
  await page.goto('/demo/payment');let release,calls=0;
  const gate=new Promise(resolve=>release=resolve);
  await page.route('**/api/payment-demo/orders',async route=>{
    if(route.request().method()!=='POST')return route.continue();calls++;
    const response=await route.fetch();await gate;await route.fulfill({response});
  });
  const button=page.getByRole('button',{name:'Tạo đơn và tiếp tục'});
  try{
    await button.click();await expect(page.getByRole('status').filter({hasText:'Đang xử lý'})).toBeVisible();
    await expect(button).toBeDisabled();await button.evaluate(el=>el.click());
  }finally{release();}
  await expect(page.getByRole('button',{name:'Thanh toán qua VNPay mô phỏng'})).toBeVisible();
  expect(calls).toBe(1);expect((await(await page.request.get(endpoint)).json()).orders).toHaveLength(1);
});

test('TC-LIVE-DEMO-TERMINAL: failed attempt stays terminal; paid receipt and activation replay unchanged',async({page})=>{
  const order=await create(page),path='/orders/'+order.id;
  expect((await post(page.request,path+'/activate',{})).status()).toBe(409);
  let row=await(await post(page.request,path+'/checkout',{request_key:key()})).json();
  const first=row.attempts[0].id;
  row=await(await post(page.request,path+'/result',{attempt_id:first,outcome:'FAILED'})).json();
  row=await(await post(page.request,path+'/result',{attempt_id:first,outcome:'PAID'})).json();
  expect(row.status).toBe('FAILED');expect(row.receipt).toBeUndefined();
  row=await(await post(page.request,path+'/checkout',{request_key:key()})).json();
  expect(row.id).toBe(order.id);expect(row.attempts).toHaveLength(2);expect(row.attempts[1].id).not.toBe(first);
  const complete={attempt_id:row.attempts[1].id,outcome:'PAID'};
  const paid=await(await post(page.request,path+'/result',complete)).json();
  expect((await(await post(page.request,path+'/result',complete)).json()).receipt).toEqual(paid.receipt);
  const active=await(await post(page.request,path+'/activate',{})).json();
  expect((await(await post(page.request,path+'/activate',{})).json()).activation).toEqual(active.activation);
  expect(active.activation.ends_at-active.activation.starts_at).toBe(30*86400);
  expect((await post(page.request,path+'/checkout',{request_key:key()})).status()).toBe(409);
  expect((await(await page.request.get(endpoint+path)).json()).attempts).toHaveLength(2);
  await page.reload();await page.getByRole('button',{name:'Xem đơn hàng'}).click();
  await expect(page.getByRole('heading',{name:'Dịch vụ demo đã kích hoạt'})).toBeVisible();
});

for(const [name,data,status] of [
  ['unknown plan',{request_key:key(),plan_id:'does-not-exist'},422],
  ['client amount',{request_key:key(),amount_vnd:1},422],
  ['empty key',{request_key:''},422],
  ['oversized key',{request_key:'x'.repeat(101)},422],
])test('TC-LIVE-DEMO-NEGATIVE: '+name,async({page})=>{
  await page.goto('/demo/payment');await expect(page.getByRole('button',{name:'Tạo đơn và tiếp tục'})).toBeVisible();
  expect((await post(page.request,'/orders',data)).status()).toBe(status);
  expect((await(await page.request.get(endpoint)).json()).orders).toEqual([]);
});

for(const width of [375,1440])test('TC-LIVE-PUBLIC: docs reload, keyboard skip navigation at '+width+'px',async({page},info)=>{
  await page.setViewportSize({width,height:900});
  expect((await page.goto('/docs/bat-dau')).status()).toBe(200);
  await expect(page.locator('.hm-docs-article')).toBeVisible();await page.reload();await expect(page.locator('.hm-docs-article')).toBeVisible();
  await page.keyboard.press('Tab');await expect(page.getByRole('link',{name:'Bỏ qua điều hướng'})).toBeFocused();
  await page.keyboard.press('Enter');await expect(page.locator('.hm-docs-article')).toBeFocused();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.screenshot({path:info.outputPath('public-docs-'+width+'.png'),fullPage:true});
  expect((await page.goto('/docs/does-not-exist')).status()).toBe(404);
});
