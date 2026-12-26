import { test, expect } from "@playwright/test";

test("property description survives create and edit without confirming amenity mentions", async ({page}) => {
  let properties = [];
  const payloads = [];
  await page.route("**/api/hm/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/hm", "");
    let data = {items:[],total:0,next_offset:null};
    if (path === "/auth/me") data = {id:"a",username:"admin",role:"ADMIN"};
    if (path === "/staff/properties" && request.method() === "GET") data = {items:properties,total:properties.length,next_offset:null};
    if ((path === "/staff/properties" && request.method() === "POST") || (path.startsWith("/staff/properties/") && request.method() === "PUT")) {
      const body = request.postDataJSON();
      payloads.push(body);
      data = {...body,version:payloads.length,media_view:[]};
      properties = [data];
    }
    await route.fulfill({status:200,contentType:"application/json",body:JSON.stringify(data)});
  });
  await page.goto("/staff/properties");
  await page.getByRole("button", {name:"Thêm bất động sản",exact:true}).click();
  await page.locator("#unit-id").fill("DESC-01");
  const description = "Nhà yên tĩnh.\nKhông có hồ bơi; gần công viên công cộng.";
  await page.getByLabel("Mô tả bất động sản", {exact:true}).fill(description);
  await expect(page.getByText("Tiện ích đã xác nhận (tùy chọn)")).toBeVisible();
  await page.getByText("Tiện ích đã xác nhận (tùy chọn)").click();
  await expect(page.getByText(/Mô tả có nhắc đến:/)).toContainText("Hồ bơi, Công viên");
  await expect(page.getByRole("checkbox", {name:"Hồ bơi",exact:true})).not.toBeChecked();
  await page.screenshot({path:"../data/property-description-form.png",fullPage:true});
  await page.getByRole("button", {name:"Lưu bất động sản",exact:true}).click();
  await expect(page.getByRole("row").filter({hasText:"DESC-01"})).toBeVisible();
  expect(payloads[0].description).toBe(description);
  expect(payloads[0].amenities).toEqual([]);
  await page.getByRole("row").filter({hasText:"DESC-01"}).getByRole("button",{name:"Sửa",exact:true}).click();
  await expect(page.getByLabel("Mô tả bất động sản", {exact:true})).toHaveValue(description);
  await page.getByLabel("Mô tả bất động sản", {exact:true}).fill(description + " Hẻm xe hơi.");
  await page.getByRole("button", {name:"Lưu bất động sản",exact:true}).click();
  await expect.poll(() => payloads.length).toBe(2);
  expect(payloads[1].description).toBe(description + " Hẻm xe hơi.");
});

async function mock(page, initial=null) {
  let actor=initial;
  let projects=[];
  let conflict=false;
  await page.route("**/api/hm/**",async route => {
    const request=route.request();
    const path=new URL(request.url()).pathname.replace("/api/hm","");
    const method=request.method();
    let status=200, data={};
    const empty={items:[],total:0,next_offset:null};
    if (path==="/auth/me") {status=actor?200:401;data=actor||{detail:"Vui lòng đăng nhập."};}
    else if (path==="/auth/login") {actor={id:"a",username:"admin",role:"ADMIN"};data=actor;}
    else if (path==="/auth/logout") {actor=null;data={ok:true};}
    else if (path==="/staff/overview") data={projects:2,properties:5,open:3,closed:1,unassigned:1};
    else if (path==="/staff/projects" && method==="GET") data={items:projects,total:projects.length,next_offset:null};
    else if (path==="/staff/projects" && method==="POST") {const body=request.postDataJSON();data={...body,version:1};projects.push(data);status=201;}
    else if (path.startsWith("/staff/projects/") && method==="PUT") {
      if (conflict) {status=409;data={detail:"Dữ liệu đã thay đổi. Tải lại trước khi lưu."};}
      else {data={...request.postDataJSON(),version:2};projects=[data];}
    }
    else if (path==="/catalog/projects" || path==="/projects") data={projects:[]};
    else if (path==="/catalog/properties" || path==="/properties") data={items:[],properties:[],total:0,next_offset:null};
    else if (path==="/sale/conversations") data={conversations:[],total:0,next_offset:null};
    else if (path.startsWith("/staff/")) data=empty;
    else if (path==="/capabilities") data={customer_ai_enabled:false,consultation_mode:"HUMAN"};
    else {status=404;data={detail:"Không tìm thấy."};}
    await route.fulfill({status,contentType:"application/json",body:JSON.stringify(data)});
  });
  return {conflict:()=>{conflict=true;},expire:()=>{actor=null;}};
}

test("anonymous navigation and typed staff URL", async ({page}) => {
  await mock(page);
  await page.goto("/");
  await expect(page.locator('a[href="/staff"]')).toHaveCount(0);
  await expect(page.locator('a[href="/sale"]')).toHaveCount(0);
  await page.goto("/staff");
  await expect(page).toHaveURL(/\/staff\/login/);
  await expect(page.getByLabel("Email hoặc tên đăng nhập",{exact:true})).toBeVisible();
});

test("login, overview, logout", async ({page}) => {
  await mock(page);
  await page.goto("/staff/login");
  await page.getByLabel("Email hoặc tên đăng nhập",{exact:true}).fill("admin");
  await page.getByLabel("Mật khẩu",{exact:true}).fill("test-ui-password");
  await page.getByRole("button",{name:"Đăng nhập",exact:true}).click();
  await expect(page).toHaveURL(/\/staff$/);
  await expect(page.locator(".site-header")).toHaveCount(0);
  await expect(page.getByRole("heading",{name:"Tổng quan",exact:true})).toBeVisible();
  await expect(page.getByRole("navigation",{name:"Điều hướng nhân viên"}).getByRole("link",{name:"Nhân viên",exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Đăng xuất",exact:true}).click();
  await expect(page).toHaveURL(/\/staff\/login/);
});

test("Sale sees inventory without mutation controls",async ({page}) => {
  await mock(page,{id:"s",username:"sale",role:"SALE"});
  await page.goto("/staff/projects");
  await expect(page.getByRole("heading",{name:"Dự án",exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"Thêm dự án",exact:true})).toHaveCount(0);
  await expect(page.getByRole("navigation",{name:"Điều hướng nhân viên"}).getByRole("link",{name:"Nhân viên",exact:true})).toHaveCount(0);
  await page.goto("/staff/accounts");
  await expect(page.getByText("Bạn không có quyền truy cập trang này.",{exact:true})).toBeVisible();
});

test("Admin creates a project and handles stale edits",async ({page}) => {
  const state=await mock(page,{id:"a",username:"admin",role:"ADMIN"});
  await page.goto("/staff/projects");
  await page.getByRole("button",{name:"Thêm dự án",exact:true}).click();
  await page.getByLabel("Mã dự án",{exact:true}).fill("PNEW");
  await page.getByLabel("Tên dự án",{exact:true}).fill("Dự án mới");
  await page.getByLabel("Quận / khu vực",{exact:true}).fill("Thủ Đức");
  await page.getByLabel("Chủ đầu tư",{exact:true}).fill("Demo");
  await page.getByLabel("Thông tin pháp lý",{exact:true}).fill("Dữ liệu giả lập");
  await page.getByLabel("Mô tả",{exact:true}).fill("Mô tả dự án kiểm thử");
  await page.getByRole("button",{name:"Lưu dự án",exact:true}).click();
  await expect(page.getByRole("row").filter({hasText:"PNEW"})).toBeVisible();
  await page.getByRole("row").filter({hasText:"PNEW"}).getByRole("button",{name:"Sửa",exact:true}).click();
  state.conflict();
  await page.getByLabel("Tên dự án",{exact:true}).fill("Bản chỉnh sửa của tôi");
  await page.getByRole("button",{name:"Lưu dự án",exact:true}).click();
  await expect(page.locator("#hm-page-content").getByRole("alert")).toContainText("Dữ liệu đã thay đổi");
  await expect(page.getByLabel("Tên dự án",{exact:true})).toHaveValue("Bản chỉnh sửa của tôi");
});

test("mobile layout and keyboard focus",async ({page}) => {
  await mock(page,{id:"a",username:"admin",role:"ADMIN"});
  await page.setViewportSize({width:390,height:844});
  await page.goto("/staff");
  await expect(page.getByRole("heading",{name:"Tổng quan",exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Mở điều hướng"}).click();
  await expect(page.getByRole("navigation",{name:"Điều hướng nhân viên"})).toBeVisible();
  await page.locator(".staff-sidebar-backdrop").click();
  await expect(page.locator(".staff-sidebar")).not.toHaveClass(/open/);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
  await page.keyboard.press("Tab");
  expect(await page.evaluate(()=>document.activeElement!==document.body)).toBe(true);
});

test("authenticated user keeps homepage and gets staff sidebar", async ({page}) => {
  await mock(page,{id:"a",username:"admin",role:"ADMIN"});
  await page.goto("/");
  await expect(page.getByRole("heading",{name:/Từ nhu cầu của bạn/})).toBeVisible();
  await expect(page.getByRole("navigation",{name:"Điều hướng nhân viên"}).getByRole("link",{name:"Nhân viên",exact:true})).toBeVisible();
  await expect(page.locator(".site-header")).toHaveCount(0);
});

test("consultation details retain assigned sale and open full history page", async ({page}) => {
  await mock(page,{id:"a",username:"admin",role:"ADMIN"});
  const consultationId="100f03bf-2d00-4000-8000-000000000001";
  await page.route("**/api/hm/staff/conversations**", async (route) => {
    const url=new URL(route.request().url());
    const detail={id:consultationId,status:"OPEN",version:4,assigned_sale:"sale-id-1",assigned_sale_name:"Quyen"};
    const body=url.pathname.endsWith(consultationId)
      ? {conversation:detail,messages:[{id:"m1",seq:1,sender_role:"CUSTOMER",text:"Tin nhắn đầu tiên",created_at:"2026-10-01T10:00:00Z"},{id:"m2",seq:2,sender_role:"SYSTEM",kind:"SYSTEM",text:"Đã phân công",created_at:"2026-10-01T10:01:00Z"}],next_before_seq:null}
      : {items:[{...detail,created_at:"2026-10-01T09:00:00Z"}],total:1,next_offset:null};
    await route.fulfill({status:200,contentType:"application/json",body:JSON.stringify(body)});
  });
  await page.goto("/staff/consultations");
  await page.getByRole("button",{name:"Xem",exact:true}).click();
  await expect(page.getByLabel("Chuyên viên phụ trách")).toHaveValue("sale-id-1");
  await expect(page.getByLabel("Chuyên viên phụ trách").locator("option:checked")).toContainText("Quyen");
  await page.getByRole("link",{name:"Xem lịch sử đầy đủ"}).click();
  await expect(page).toHaveURL(new RegExp(`/staff/consultations/${consultationId}/history$`));
  await expect(page.getByText("Tin nhắn đầu tiên",{exact:true})).toBeVisible();
  await expect(page.getByText("Đã phân công",{exact:true})).toBeVisible();
  await expect(page.getByText("Khách hàng ·")).toBeVisible();
  await expect(page.getByText("Thông báo hệ thống ·")).toBeVisible();
});
