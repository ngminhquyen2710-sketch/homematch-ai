import { test, expect } from '@playwright/test';

const token='synthetic-private-result-token';
const publication={criteria:{budget:3000000000,bedrooms:2},message:'Danh sách mô phỏng đã được kiểm tra.',items:[{
  unit_id:'P-RESULT-01',media:[],finance:null,evidence:{unit:{project_name:'Dự án mô phỏng',price:2800000000,
    bedrooms:2,area:70,floor:5,district:'Quận Cầu Giấy'},hard:[],matched:[],tradeoffs:[],unknown:[],score:0,preference_count:0}
}],blockers:[]};

async function fixture(page) {
  let revoked=false;
  const feedback=[],reads=[];
  await page.route('https://fonts.googleapis.com/**',r=>r.fulfill({body:'',contentType:'text/css'}));
  await page.route('https://fonts.gstatic.com/**',r=>r.abort());
  await page.route('**/api/hm/**',async route=>{
    const request=route.request(),path=new URL(request.url()).pathname.replace('/api/hm','');
    let status=404,data={detail:'Kết quả không khả dụng hoặc cần được kiểm tra lại.'};
    if(path==='/result') {
      reads.push(request.headers().authorization);
      if(!revoked && request.headers().authorization==='Bearer '+token) {status=200;data=publication;}
    } else if(path==='/feedback' && request.method()==='POST' && !revoked && request.headers().authorization==='Bearer '+token) {
      feedback.push(request.postDataJSON());status=201;data={id:'synthetic-feedback'};
    } else if(path==='/auth/me') {status=401;data={detail:'Anonymous'};}
    await route.fulfill({status,json:data});
  });
  return {feedback,reads,revoke:()=>{revoked=true;}};
}

test('private report preserves approved output feedback reload and revocation',async ({page})=>{
  const state=await fixture(page);
  await page.setViewportSize({width:390,height:844});
  await page.goto('/result#token='+token);
  await expect(page.locator('.recommendation-unit')).toHaveCount(1);
  await expect(page.getByRole('heading',{name:'Kết quả tư vấn đã được kiểm tra',exact:true})).toBeVisible();
  await expect(page).toHaveURL(/\/result$/);
  expect(state.reads).toEqual(['Bearer '+token]);
  await expect(page.getByRole('button',{name:'Phê duyệt và phát hành',exact:true})).toHaveCount(0);
  const message='Tôi muốn trao đổi thêm về căn hộ được đề xuất.';
  await page.getByLabel('Nội dung',{exact:true}).fill(message);
  await page.getByRole('button',{name:'Gửi phản hồi',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'Đã gửi tới chuyên viên'})).toBeVisible();
  expect(state.feedback).toHaveLength(1);
  expect(state.feedback[0]).toMatchObject({kind:'QUESTION',unit_id:null,message,phone:null,consent:null});
  expect(state.feedback[0].idempotency_key).toBeTruthy();
  await page.reload();
  await expect(page.locator('.recommendation-unit')).toHaveCount(1);
  state.revoke();
  await page.getByRole('button',{name:/Kiểm tra cập nhật/}).click();
  await expect(page.locator('p[role="alert"]')).toContainText('không khả dụng');
  await expect(page.locator('.recommendation-unit')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Gửi phản hồi',exact:true})).toHaveCount(0);
});

test('missing or invalid tokens reveal no private report or feedback controls',async ({page})=>{
  const state=await fixture(page);
  await page.goto('/result');
  await expect(page.locator('p[role="alert"]')).toContainText('Cần liên kết riêng');
  expect(state.reads).toEqual([]);
  // Navigate away first: a same-document hash change does not remount Result.
  await page.goto('/docs');
  await page.goto('/result#token=synthetic-invalid-token');
  await expect(page.locator('p[role="alert"]')).toContainText('không khả dụng');
  await expect(page.locator('.recommendation-unit')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Gửi phản hồi',exact:true})).toHaveCount(0);
  expect(state.feedback).toEqual([]);
});
