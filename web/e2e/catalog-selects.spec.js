import { test, expect } from "@playwright/test";
import { money, formatBillion } from "../lib/api.js";

// Remote font availability must not block local screenshot verification.
process.env.PW_TEST_SCREENSHOT_NO_FONTS_READY = "1";

async function mock(page, admin = false) {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.route("**/api/hm/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/hm", "");
    let data = {items: [], total: 0, next_offset: null};
    let status = 200;
    if (path === "/auth/me") { status = admin ? 200 : 401; data = admin ? {id:"admin", role:"ADMIN", username:"admin"} : {detail:"anonymous"}; }
    if (path === "/catalog/filters") data = {districts:["Quận Cầu Giấy", "Huyện Bình Chánh"]};
    if (path === "/catalog/projects") data = {projects:[{id:"REAL",name:"Dự án Thực",district:"Quận Cầu Giấy",unit_count:1}]};
    if (path === "/catalog/properties") data = {items:[{id:"real-unit",project_id:"REAL",project_name:"Dự án Thực",district:"Quận Cầu Giấy",price:3000000000,bedrooms:2,area:70,title:"Căn hộ minh họa"}],total:1,next_offset:null};
    if (path === "/capabilities") data = {customer_ai_enabled:false};
    if (path === "/staff/inventory-readiness") data = {blockers:[],owners:[],ready:false};
    await route.fulfill({status, contentType:"application/json", body:JSON.stringify(data)});
  });
}

test("homepage browsing keeps real catalog facets available", async ({page}) => {
  await mock(page);
  await page.goto("/");
  await page.getByRole("link", {name:"Khám phá kho demo"}).click();
  await expect(page).toHaveURL(/\/homes$/);
  await page.getByRole("button", {name:"Bộ lọc",exact:true}).click();
  await page.getByRole("button", {name:/^Khu vực:/}).click();
  await expect(page.getByRole("option", {name:"Quận 9",exact:true})).toHaveCount(0);
  await page.getByRole("option", {name:"Quận Cầu Giấy",exact:true}).click();
  await page.getByRole("button", {name:/^Dự án \/ Khu vực:/}).click();
  await page.getByRole("option", {name:/Dự án Thực/}).click();
  await expect(page.getByRole("button", {name:/^Dự án \/ Khu vực:/})).toContainText("Dự án Thực");
  await expect(page.locator(".filter-trigger-meta")).toContainText("1 căn hộ");
});

test("mobile catalog dropdown fits and Escape restores focus", async ({page}) => {
  await page.setViewportSize({width:375,height:812});
  await mock(page);
  await page.goto("/homes");
  await page.getByRole("button", {name:"Bộ lọc",exact:true}).click();
  const trigger = page.getByRole("button", {name:/^Khu vực:/});
  await trigger.click();
  const dropdown = page.locator(".custom-select-dropdown");
  const bounds = await dropdown.boundingBox();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(375);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
});

test("staff locations depend on province and price has no fractional suffix", async ({page}, testInfo) => {
  await mock(page, true);
  await page.goto("/staff/properties", {waitUntil:"domcontentloaded"});
  await page.getByRole("button", {name:/Thêm bất động sản/}).click();
  await expect(page.getByRole("button", {name:/^Quận \/ huyện:/})).toBeDisabled();
  await page.getByRole("button", {name:/^Thành phố:/}).click();
  await page.getByRole("combobox", {name:"Tìm tỉnh / thành phố..."}).fill("ha noi");
  await page.getByRole("option", {name:"Thành phố Hà Nội",exact:true}).click();
  await page.getByRole("button", {name:/^Quận \/ huyện:/}).click();
  await page.screenshot({animations:"disabled", path:testInfo.outputPath("property-location-dropdown.png")});
  await page.getByRole("combobox", {name:"Tìm quận / huyện..."}).fill("cau giay");
  await page.getByRole("option", {name:"Quận Cầu Giấy",exact:true}).click();
  await page.getByRole("button", {name:/^Thành phố:/}).click();
  await page.getByRole("combobox", {name:"Tìm tỉnh / thành phố..."}).fill("da nang");
  await page.getByRole("option", {name:"Thành phố Đà Nẵng",exact:true}).click();
  await expect(page.getByRole("button", {name:/^Quận \/ huyện:/})).toContainText("Chọn quận / huyện");
  await page.getByRole("button", {name:/^Quận \/ huyện:/}).click();
  await expect(page.getByRole("option", {name:"Quận Cầu Giấy",exact:true})).toHaveCount(0);
  await page.getByRole("combobox", {name:"Tìm quận / huyện..."}).press("Escape");
  const price = page.getByLabel("Giá (VND)", {exact:true});
  await expect(price).toHaveValue("1,000,000,000");
  await price.fill("1,234,567,890.00");
  await price.blur();
  await expect(price).toHaveValue("1,234,567,890");
});

test("VND formatter shares comma grouping and compact amounts retain value", () => {
  expect(money(1000)).toBe("1,000 VNĐ");
  expect(money(1234567.89)).toBe("1,234,568 VNĐ");
  expect(formatBillion(3500000000)).toBe("3.5 tỷ VNĐ");
  expect(formatBillion(1000000000)).toBe("1 tỷ VNĐ");
});
