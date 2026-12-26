import {test,expect} from '@playwright/test';

for(const [width,outdated] of [[1440,false],[375,false],[1440,true],[375,true]])test(`Agency private ${outdated?'outdated ':''}result and consent at ${width}px`,async({page},testInfo)=>{
  await page.setViewportSize({width,height:950});
  if(width===375)await page.addInitScript(()=>Object.defineProperty(window,'sessionStorage',{get(){throw new DOMException('Storage blocked','SecurityError');}}));
  const writes=[];
  await page.route('**/api/hm/**',async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith('/result')){
      expect(path).toBe('/api/hm/agencies/synthetic-agency/result');
      expect(route.request().headers().authorization).toBe('Bearer synthetic-private-token');
      return route.fulfill({json:{message:'Thông báo minh họa: chuyên viên cần kiểm tra thêm chi phí trước khi gửi đề xuất mới.',outdated_reason:outdated?'Căn minh họa: giá đã thay đổi; cần chuyên viên kiểm tra lại.':null,publication_id:'synthetic-publication',requirement_version:2,reviewer_name:'Chuyên viên minh họa',reviewed_at:'2026-10-08T07:00:00Z',introduction:'Kho nhà minh họa chưa có căn đáp ứng điều kiện bắt buộc. Chuyên viên sẽ trao đổi thêm nếu bạn muốn điều chỉnh.',criteria:{budget:3000000000,budget_basis:'ALL_IN',budget_limit:'FLEXIBLE',property_price_cap:2700000000,bedrooms:2,unknown:['Cần kiểm tra chi phí bảo trì với chủ nhà']},items:[]}});
    }
    if(path.endsWith('/feedback')){writes.push(route.request().postDataJSON());return route.fulfill({json:{id:'synthetic-feedback'}});}
    await route.fulfill({json:{items:[],projects:[]}});
  });
  await page.goto('/result?agency=synthetic-agency#token=synthetic-private-token');
  await expect(page.getByRole('heading',{name:outdated?'Bản tư vấn cần kiểm tra lại':'Chưa có căn hộ phù hợp với nhu cầu',exact:true})).toBeVisible();
  if(outdated)await expect(page.locator('.result-outdated[role="alert"]')).toContainText('giá đã thay đổi');
  await expect(page.getByText('Ưu tiên · Có thể trao đổi thêm',{exact:true})).toBeVisible();
  await expect(page.getByText(/Đã duyệt bởi Chuyên viên minh họa/)).toBeVisible();
  await page.getByRole('button',{name:/^Loại phản hồi:/}).click();
  await page.getByRole('option',{name:/Tôi muốn chuyên viên gọi lại/}).click();
  await page.getByLabel('Số điện thoại nhận tư vấn').fill('0901234567');
  await expect(page.getByRole('button',{name:'Gửi phản hồi',exact:true})).toBeDisabled();
  await page.getByRole('checkbox',{name:/Tôi đồng ý nhận cuộc gọi tư vấn từ chuyên viên phụ trách/}).check();
  await expect(page.getByRole('button',{name:'Gửi phản hồi',exact:true})).toBeEnabled();
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo({top:0,behavior:'instant'});});
  await page.screenshot({path:testInfo.outputPath(`${outdated?'outdated-':''}result-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.getByRole('button',{name:'Gửi phản hồi',exact:true}).click();
  await expect(page.getByText(/Đã gửi tới chuyên viên/)).toBeVisible();
  expect(writes).toHaveLength(1);expect(writes[0].consent).toBe(true);expect(writes[0].idempotency_key).toBeTruthy();
  expect(page.url()).toContain('?agency=synthetic-agency');expect(page.url()).not.toContain('#token');
});
