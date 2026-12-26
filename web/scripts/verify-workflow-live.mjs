import { chromium,expect } from '@playwright/test';
import { spawn,spawnSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

const fixture=JSON.parse(process.env.HM_BROWSER_FIXTURE);
const base='http://localhost:3029';
const env={...process.env,HM_API_INTERNAL:fixture.api,HM_NEXT_DIST_DIR:'.next-live-qa'};
const build=spawnSync(process.execPath,['node_modules/next/dist/bin/next','build'],{env,encoding:'utf8',windowsHide:true});
if(build.status!==0)throw new Error(build.stdout+build.stderr);
const server=spawn(process.execPath,['node_modules/next/dist/bin/next','start','--hostname','127.0.0.1','--port','3029'],{env,stdio:'ignore',windowsHide:true});
let browser,page;
const checks=[];
const headers={'Origin':base,'X-HomeMatch':'1'};
const nowLocal=()=>{const d=new Date(Date.now()-60000);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);};
async function capture(target,name){await target.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});await target.screenshot({path:join(fixture.evidence,name),fullPage:true});}
async function json(context,path,method='GET',body) {
  const response=await context.request.fetch(base+'/api/hm'+path,{method,headers,data:body});
  if(!response.ok())throw new Error(`${method} ${path}: ${response.status()} ${await response.text()}`);
  return response.json();
}
async function staffContext(role){const ctx=await browser.newContext({viewport:{width:1440,height:950}});await ctx.addCookies([{name:'hm_sale',value:'synthetic-session-'+role+'-a',domain:'localhost',path:'/api/hm'}]);return ctx;}
try {
  for(let i=0;i<100;i++){try{if((await fetch(base+'/staff/login')).ok)break;}catch{}await new Promise(r=>setTimeout(r,100));}
  browser=await chromium.launch();
  const owner=await staffContext('owner'),sale=await staffContext('sale');
  const readiness=await json(owner,'/staff/inventory-readiness');
  await json(owner,'/staff/inventory-source-policy','PUT',{version:readiness.version,source_owner:'sale-a',freshness_hours:24});
  const properties=await json(sale,'/staff/properties');
  const property=properties.items.find(x=>x.id===fixture.property);
  await json(sale,`/staff/properties/${encodeURIComponent(property.id)}/verify-source`,'POST',{version:property.version,verified_at:new Date(Date.now()-60000).toISOString(),note:'Synthetic source verified through the live runtime API'});
  expect((await json(sale,'/staff/inventory-readiness')).ready).toBe(true);checks.push('owner policy and named source verifier under runtime RLS');
  const inventoryPage=await owner.newPage();await inventoryPage.goto(base+'/staff/properties');await inventoryPage.getByText('Kiểm tra nguồn và độ mới của kho nhà',{exact:true}).click();
  await expect(inventoryPage.getByLabel('Thời hạn kiểm tra được thống nhất (giờ)')).toHaveValue('24');
  await inventoryPage.getByText('Nhập và kiểm tra tệp kho nhà',{exact:true}).click();
  await inventoryPage.getByLabel('Tên nguồn ổn định',{exact:true}).fill('synthetic-browser-source');
  await inventoryPage.getByLabel('Căn cứ được phép sử dụng dữ liệu',{exact:true}).fill('Synthetic operator authorized to import these fixture listings.');
  await inventoryPage.getByLabel('Chọn tệp CSV hoặc JSON').setInputFiles({name:'synthetic.csv',mimeType:'text/csv',buffer:Buffer.from('source_listing_id,price,area,title,district,availability\nNEW-1,900000000,45,Synthetic imported home,Synthetic district,UNKNOWN')});
  await expect(inventoryPage.getByLabel('Dữ liệu JSON để kiểm tra hoặc sửa',{exact:true})).toHaveValue(/NEW-1/);
  await inventoryPage.getByRole('button',{name:'Kiểm tra tệp trước khi nhập'}).click();await expect(inventoryPage.getByText(/1 căn mới · 0 căn cập nhật/)).toBeVisible();
  await capture(inventoryPage,'live-inventory-1440.png');
  await inventoryPage.setViewportSize({width:375,height:950});await capture(inventoryPage,'live-inventory-375.png');
  expect(await inventoryPage.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await inventoryPage.getByRole('checkbox',{name:/Tôi đã kiểm tra nguồn, ánh xạ/}).check();await inventoryPage.getByRole('button',{name:'Nhập những thay đổi đã kiểm tra'}).click();await expect(inventoryPage.getByText('Đã gửi lần nhập vào hàng đợi. Kiểm tra tiến trình để biết khi nào kho cập nhật.')).toBeVisible();await expect.poll(async()=>{await inventoryPage.getByRole('button',{name:'Kiểm tra tiến trình nhập',exact:true}).click();return inventoryPage.getByText(/Đã nhập 1 căn mới và cập nhật 0 căn/).isVisible();},{timeout:15000}).toBe(true);await inventoryPage.reload();await inventoryPage.getByText('Nhập và kiểm tra tệp kho nhà',{exact:true}).click();await expect(inventoryPage.getByText('Đã hoàn tất nhập kho',{exact:true})).toBeVisible();await capture(inventoryPage,'live-import-complete-375.png');await inventoryPage.setViewportSize({width:1440,height:950});await capture(inventoryPage,'live-import-complete-1440.png');checks.push('CSV preview and reviewed import use runtime RLS; no omitted-row deletion');
  page=await sale.newPage();await page.goto(base+'/staff/chat');
  async function intake(text){await page.getByText('Bắt đầu tư vấn từ yêu cầu có sẵn',{exact:true}).click();await page.getByLabel('Nội dung yêu cầu',{exact:true}).fill(text);const response=page.waitForResponse(r=>r.url().endsWith('/sale/consultations')&&r.request().method()==='POST');await page.getByRole('button',{name:'Tạo tư vấn',exact:true}).click();return (await response).json();}
  const conv=await intake('Synthetic live buyer needs two bedrooms, firm property budget two billion.');
  const panel=page.getByRole('region',{name:'Chuẩn bị và duyệt tư vấn'});
  await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('2000000000');await panel.getByLabel('Phòng ngủ tối thiểu').fill('2');
  await panel.getByLabel('Ngân sách bao gồm').selectOption('PROPERTY_PRICE');await panel.getByLabel('Giới hạn ngân sách').selectOption('FIRM');
  await panel.getByRole('button',{name:'Đề xuất nhu cầu để khách xác nhận'}).click();
  await panel.getByText('Ghi nhận khách đã đồng ý qua kênh bên ngoài',{exact:true}).click();await panel.getByLabel('Thời gian khách đồng ý').fill(nowLocal());await panel.getByLabel('Nội dung đã thống nhất').fill('Synthetic buyer explicitly agreed the two bedroom firm property budget.');
  await panel.getByRole('button',{name:'Ghi nhận khách đã đồng ý',exact:true}).click();
  await panel.getByRole('button',{name:'Tìm căn theo nhu cầu đã xác nhận'}).click();await expect(panel.getByRole('button',{name:'Duyệt và đăng vào hội thoại'})).toBeEnabled();
  await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();await panel.getByLabel('Ngân sách (VNĐ)',{exact:true}).fill('1900000000');
  await intake('Synthetic second buyer has independent unsaved needs.');await expect(panel.getByLabel('Ngân sách (VNĐ)',{exact:true})).toHaveValue('');
  await page.locator('.sales-inbox-item').filter({hasText:conv.id.slice(0,8)}).click();await panel.getByText('Nhu cầu và điểm cần làm rõ',{exact:true}).click();await expect(panel.getByLabel('Ngân sách (VNĐ)',{exact:true})).toHaveValue('1900000000');checks.push('customer switch preserves isolated unsaved profile');
  await panel.getByRole('button',{name:'Duyệt và đăng vào hội thoại'}).click();await expect(panel.getByText('Đã duyệt · Chờ chia sẻ',{exact:true})).toBeVisible();
  const path='/conversations/'+conv.id;
  const workflow=await json(sale,path+'/workflow');
  const link=await json(sale,path+'/publications/'+workflow.publication.id+'/share','POST',{ticket_version:workflow.conversation.ticket_version,expires_at:new Date(Date.now()+86400000).toISOString(),idempotency_key:randomUUID()});
  const buyer=await browser.newContext({viewport:{width:375,height:950}});const result=await buyer.newPage();
  await result.goto(base+`/result?agency=${fixture.agency}#token=${link.token}`);await expect(result.getByRole('heading',{name:'Kết quả tư vấn đã được kiểm tra',exact:true})).toBeVisible();
  await result.getByRole('button',{name:/^Loại phản hồi:/}).click();await result.getByRole('option',{name:/Tôi muốn chuyên viên gọi lại/}).click();await result.getByLabel('Số điện thoại nhận tư vấn').fill('+84 (90) 123-4567');await result.getByRole('checkbox',{name:/Tôi đồng ý nhận cuộc gọi tư vấn từ chuyên viên phụ trách/}).check();await result.getByRole('button',{name:'Gửi phản hồi',exact:true}).click();await expect(result.getByText(/Đã gửi tới chuyên viên/)).toBeVisible();
  expect((await json(sale,path+'/workflow')).follow_ups[0].phone).toBe('+84901234567');checks.push('mobile private result callback normalized and assigned');
  await capture(result,'live-result-375.png');
  const saved=await json(owner,'/staff/properties');const changed=saved.items.find(x=>x.id===fixture.property);
  const fields=['id','project_id','property_type','title','city','district','address','price','bedrooms','area','floor','storeys','entrance_direction','legal_status','latitude','longitude','source_provider','source_listing_id','source_payload','verified_info','unverified_info','description','balcony','view','amenities','availability','published','archived','media','version'];
  const update=Object.fromEntries(fields.map(k=>[k,changed[k]]));update.price=3000000000;await json(owner,'/staff/properties/'+encodeURIComponent(changed.id),'PUT',update);
  await result.getByRole('button',{name:'Kiểm tra cập nhật',exact:true}).click();await expect(result.locator('.result-outdated')).toBeVisible();
  const stale=await buyer.request.post(base+'/api/hm/agencies/'+fixture.agency+'/feedback',{headers:{...headers,Authorization:'Bearer '+link.token},data:{kind:'INTEREST',unit_id:property.id,idempotency_key:randomUUID()}});expect(stale.status()).toBe(409);checks.push('stale source blocks new interest while historical result remains');
  await capture(result,'live-outdated-375.png');
  let meta=await json(sale,path);const close={version:meta.version,reason:'MANUAL_CONTINUATION',note:'Synthetic continuation by telephone after source review',idempotency_key:randomUUID()};
  await page.getByRole('button',{name:'Đóng chat',exact:true}).click();await page.getByLabel('Ghi chú đóng',{exact:true}).fill(close.note);const closing=page.waitForResponse(r=>r.url().endsWith(path+'/close')&&r.request().method()==='POST');await page.getByRole('button',{name:'Xác nhận đóng',exact:true}).click();expect((await closing).status()).toBe(200);expect((await json(sale,path+'/workflow')).outcome.reason).toBe(close.reason);
  meta=await json(sale,path);await json(sale,path+'/reopen','POST',{version:meta.version,reviewed_current_needs_and_inventory:true,note:'Synthetic current needs and inventory checked',idempotency_key:randomUUID()});
  let reopened=await json(sale,path+'/workflow');expect(reopened.requirement).toBeNull();expect(reopened.proposal.profile.bedrooms).toBe(2);
  await json(sale,path+'/criteria/patch','POST',{ticket_version:reopened.conversation.ticket_version,patch:{budget:1800000000},idempotency_key:randomUUID()});reopened=await json(sale,path+'/workflow');expect(reopened.proposal.profile.bedrooms).toBe(2);checks.push('chat closure uses outcome; reopen partial patch keeps needs without authority');
  const updated=page.waitForResponse(r=>r.url().endsWith(path+'/workflow')&&r.request().method()==='GET');await panel.getByRole('button',{name:'Kiểm tra cập nhật',exact:true}).click();await (await updated).finished();await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));await expect(panel.getByText('Tạm dừng hoặc đóng tư vấn',{exact:true})).toBeVisible();if(!await panel.getByLabel('Trạng thái').isVisible())await panel.getByText('Tạm dừng hoặc đóng tư vấn',{exact:true}).click();await panel.getByLabel('Trạng thái').selectOption('CLOSED');await panel.getByLabel('Ghi chú và bước tiếp theo',{exact:true}).fill('Synthetic closed via the workflow outcome entry point');const outcome=page.waitForResponse(r=>r.url().endsWith(path+'/outcome')&&r.request().method()==='POST');await panel.getByRole('button',{name:'Lưu trạng thái tư vấn',exact:true}).click();const outcomeResponse=await outcome;expect(outcomeResponse.status(),await outcomeResponse.text()).toBe(200);checks.push('workflow closure uses the same lifecycle policy');
  await json(sale,`/staff/properties/${encodeURIComponent(property.id)}/verify-source`,'POST',{version:changed.version+1,verified_at:new Date(Date.now()-60000).toISOString(),note:'Synthetic changed source price rechecked through live API'});
  meta=await json(sale,path);await json(sale,path+'/reopen','POST',{version:meta.version,reviewed_current_needs_and_inventory:true,note:'Synthetic changed listing and needs reviewed',idempotency_key:randomUUID()});
  reopened=await json(sale,path+'/workflow');await json(sale,path+'/criteria/external-confirm','POST',{ticket_version:reopened.conversation.ticket_version,proposal_id:reopened.proposal.id,proposal_version:reopened.proposal.version,source:'PHONE',note:'Synthetic buyer reconfirmed the current budget and two bedroom need',agreement_at:new Date(Date.now()-60000).toISOString(),idempotency_key:randomUUID()});
  meta=await json(sale,path);const empty=await json(sale,path+'/assistant-runs','POST',{ticket_version:meta.ticket_version,requirement_version:meta.requirement_version,idempotency_key:randomUUID()});expect(empty.items_count).toBe(0);
  await json(sale,path+'/drafts/'+empty.draft_id+'/approve-send','POST',{version:1,ticket_version:meta.ticket_version,idempotency_key:randomUUID()});checks.push('verified changed inventory permits honest reviewed no-match');
  await panel.getByRole('button',{name:'Kiểm tra cập nhật',exact:true}).click();await expect(panel.getByText('Cần liên hệ khách',{exact:true})).toBeVisible();await capture(page,'live-workflow-1440.png');await page.setViewportSize({width:375,height:950});await page.getByRole('button',{name:'Hồ sơ & đề xuất',exact:true}).click();await capture(page,'live-workflow-375.png');await result.setViewportSize({width:1440,height:950});await capture(result,'live-outdated-1440.png');
  writeFileSync(join(fixture.evidence,'checks.json'),JSON.stringify({checks,api:'live uvicorn',database:'non-owner RLS',proxy:'production Next',interceptedResponses:false,providerCalls:0},null,2));
  console.log(JSON.stringify({passed:checks.length,evidence:fixture.evidence}));
} catch(error){if(page)await capture(page,'failure.png').catch(()=>{});throw error;}
finally {await browser?.close();server.kill();}
