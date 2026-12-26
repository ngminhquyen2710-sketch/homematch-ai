import {test,expect} from '@playwright/test';

async function fixture(page){
  const requests=[],messages=new Map();
  await page.addInitScript(()=>{
    window.__eventUrls=[];
    window.EventSource=class {constructor(url){window.__eventUrls.push(url);queueMicrotask(()=>this.onopen?.());}addEventListener(){}close(){}};
  });
  await page.route('**/api/hm/**',async route=>{
    const request=route.request(),url=new URL(request.url());
    const raw=url.pathname.replace('/api/hm','');
    if(raw==='/auth/me')return route.fulfill({status:401,json:{detail:'Anonymous'}});
    const match=raw.match(/^\/agencies\/([^/]+)(.*)$/),slug=match?.[1]||'legacy-homematch',path=match?.[2]||raw;
    requests.push({raw,role:request.headers()['x-homematch-role']});
    const unit={id:'unit-one',title:'Căn hộ gốc',project_id:'project-one',project_name:'Dự án gốc',district:'Quận 1',price:2000000000,bedrooms:2,area:60,floor:5,media:[],amenities:[],availability:'AVAILABLE',description:'Căn hộ cho người mua.'};
    let json={items:[],total:0,next_offset:null};
    if(path==='/capabilities')json={agency:{slug,name:slug},customer_ai_enabled:false};
    if(path==='/catalog/projects')json={projects:[{id:'project-one',name:'Dự án gốc',district:'Quận 1',unit_count:1}]};
    if(path==='/catalog/properties')json={items:[unit],total:1,next_offset:null};
    if(path==='/catalog/properties/unit-one')json=unit;
    if(path==='/customer/session')json={session_id:'session-'+slug,conversation_id:'conversation-'+slug};
    if(path.startsWith('/conversations/')){
      const id=path.split('/')[2];
      if(path.endsWith('/messages')){
        const list=messages.get(id)||[];
        if(request.method()==='POST'){
          json={id:'message-'+(list.length+1),seq:list.length+1,sender_role:'CUSTOMER',kind:'TEXT',text:request.postDataJSON().text,created_at:new Date().toISOString()};
          list.push(json);messages.set(id,list);
        }else json={messages:list,next_before_seq:null};
      }else json={id,assigned_sale:null,status:'OPEN',version:1};
    }
    await route.fulfill({json});
  });
  return requests;
}

for(const width of [1440,375])for(const prefix of ['', '/agencies/legacy-homematch','/agencies/team1'])test(`buyer navigation and chat ${prefix||'default'} at ${width}px`,async({page})=>{
  const requests=await fixture(page);
  await page.setViewportSize({width,height:900});
  await page.goto(prefix+'/homes');
  await expect(page.getByRole('link',{name:'Căn hộ gốc',exact:true}).first()).toBeVisible();
  const card=page.locator('.property-card').first();
  await expect(page.locator(`a[href="${prefix}/chat?unit_id=unit-one"]`).first()).toHaveCount(1);
  await expect(page.locator('.hm-header .hm-brand')).toHaveAttribute('href',prefix||'/');
  const menu=page.getByRole('button',{name:'Mở menu điều hướng'});
  if(await menu.isVisible())await menu.click();
  await page.locator('.hm-header').getByRole('link',{name:'Tư vấn trực tuyến',exact:true}).click();
  await expect(page).toHaveURL(new RegExp(prefix+'/chat$'));
  const composer=page.getByPlaceholder(/Nhập nội dung trao đổi/);
  await expect(composer).toBeEnabled();
  await composer.fill('Tôi muốn xem căn hộ gốc.');
  await page.getByRole('button',{name:'Gửi',exact:true}).click();
  await expect(page.getByText('Tôi muốn xem căn hộ gốc.',{exact:true})).toBeVisible();
  await expect(page.locator('.buyer-chat-actions').getByRole('link',{name:'Xem căn hộ',exact:true})).toHaveCount(0);
  expect(await page.evaluate(()=>window.__eventUrls.at(-1))).toContain(prefix?'/api/hm'+prefix:'/api/hm');
  expect(requests.every(row=>row.role==='customer'||row.role==='CUSTOMER')).toBe(true);
  expect(requests.every(row=>prefix ? row.raw.startsWith(prefix) : !row.raw.startsWith('/agencies/'))).toBe(true);
  const footer=page.locator('.hm-footer');
  await expect(footer.getByRole('link',{name:'Tư vấn trực tuyến',exact:true})).toHaveAttribute('href',prefix+'/chat');
  await page.goto(prefix+'/about');
  await expect(page.getByRole('link',{name:'Chat với chuyên viên',exact:true})).toHaveAttribute('href',prefix+'/chat');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
});

test('the short original agency URL redirects and preserves the property context',async({page})=>{
  await fixture(page);
  await page.goto('/legacy-homematch/chat?unit_id=unit-one');
  await expect(page).toHaveURL(/\/agencies\/legacy-homematch\/chat\?unit_id=unit-one$/);
  await expect(page.getByPlaceholder(/Nhập nội dung trao đổi/)).toBeEnabled();
  await expect(page.locator('a[href="/agencies/legacy-homematch/homes/unit-one"]').first()).toBeVisible();
});
