import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";

const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jB1kAAAAASUVORK5CYII=", "base64");
const previewPhoto = readFileSync(new URL("../public/properties/1.jpg", import.meta.url));
const asset = (id) => ({ asset_id: id, path: `https://res.cloudinary.com/test-cloud/image/upload/v1/${id}.png`, thumbnail: `https://res.cloudinary.com/test-cloud/image/upload/v1/${id}.png`, card: `https://res.cloudinary.com/test-cloud/image/upload/v1/${id}.png`, width: 1000, height: 800 });

async function mock(page, { failCompletion = false } = {}) {
  const state = { signatures: 0, uploads: 0, completions: 0, saves: [], projectSaves: [] };
  let project = { id: "PX", name: "Dự án kiểm thử", district: "Thủ Đức", developer: "Demo", legal_status: "Giả lập", description: "Mô tả", published: true, archived: false, version: 1, cover: null, unit_count: 1 };
  let unit = { id: "PX-01", project_id: "PX", price: 3000000000, bedrooms: 2, area: 70, floor: 10, balcony: null, view: null, amenities: [], availability: "AVAILABLE", published: true, archived: false, version: 1, media: [] };
  const enrich = (p) => ({ ...p, ...asset(p.asset_id) });
  await page.route("https://res.cloudinary.com/**", (route) => route.fulfill({ contentType: "image/jpeg", body: previewPhoto }));
  await page.route("https://api.cloudinary.com/**", (route) => { state.uploads++; return route.fulfill({ contentType: "application/json", body: "{}" }); });
  await page.route("**/api/hm/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/hm", "");
    const method = request.method();
    let status = 200, data = {};
    if (path === "/auth/me") data = { id: "admin", username: "admin", role: "ADMIN" };
    else if (path === "/staff/properties" && method === "GET") data = { items: [{ ...unit, media_view: unit.media.map(enrich) }], total: 1, next_offset: null };
    else if (path === "/staff/projects" && method === "GET") data = { items: [{ ...project, media_view: project.cover ? [enrich(project.cover)] : [] }], total: 1, next_offset: null };
    else if (path === "/staff/properties/PX-01" && method === "PUT") { state.saves.push(request.postDataJSON()); unit = { ...request.postDataJSON(), version: unit.version + 1 }; data = unit; }
    else if (path === "/staff/properties" && method === "POST") { state.saves.push(request.postDataJSON()); unit = { ...request.postDataJSON(), version: 1 }; data = unit; status = 201; }
    else if (path === "/staff/projects/PX" && method === "PUT") { state.projectSaves.push(request.postDataJSON()); project = { ...request.postDataJSON(), version: project.version + 1 }; data = project; }
    else if (path === "/staff/media/uploads") { state.signatures++; data = { id: `asset${state.signatures}`, upload_url: "https://api.cloudinary.com/v1_1/test-cloud/image/upload", params: { timestamp: 1, signature: "mock-signature", public_id: `asset${state.signatures}`, api_key: "public-key" } }; }
    else if (path.endsWith("/complete")) {
      state.completions++;
      if (failCompletion && state.completions === 1) { status = 502; data = { detail: "Dịch vụ ảnh chưa phản hồi. Vui lòng thử lại." }; }
      else data = asset(path.split("/").at(-2));
    }
    else if (path === "/staff/media") data = { items: [asset("library1")], next_offset: null };
    else if (path === "/catalog/projects" || path === "/projects") data = { projects: [{ ...project, cover: project.cover ? enrich(project.cover) : null }] };
    else if (path === "/catalog/properties" || path === "/properties") data = { properties: [{ ...unit, project_name: project.name, media: unit.media.map(enrich) }], items: [{ ...unit, media: unit.media.map(enrich) }], total: 1 };
    else if (path === "/catalog/properties/PX-01") data = { ...unit, project_name: project.name, media: unit.media.map(enrich) };
    else if (path === "/catalog/media") data = { items: [{ unit_id: unit.id, media: unit.media.map(enrich) }] };
    else if (path === "/capabilities") data = { customer_ai_enabled: false, consultation_mode: "HUMAN" };
    else data = { items: [], total: 0, next_offset: null };
    await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
  });
  return state;
}

test("upload, reorder, metadata, save, reopen and gallery removal", async ({ page }) => {
  const state = await mock(page);
  await page.goto("/staff/properties");
  await page.getByRole("button", { name: "Sửa", exact: true }).click();
  await page.getByLabel("Tải ảnh lên Ảnh bất động sản").setInputFiles([
    { name: "living.png", mimeType: "image/png", buffer: png }, { name: "kitchen.png", mimeType: "image/png", buffer: png },
  ]);
  await expect(page.getByLabel("Mô tả ảnh 2", { exact: true })).toHaveValue("kitchen");
  await page.getByLabel("Mô tả ảnh 1", { exact: true }).fill("Living room");
  await page.getByLabel("Chú thích", { exact: true }).first().fill("Morning sun");
  await page.getByRole("button", { name: "Đưa ảnh 2 lên", exact: true }).click();
  await page.getByRole("button", { name: "Lưu bất động sản", exact: true }).click();
  await expect.poll(() => state.saves.length).toBe(1);
  expect(state.saves[0].media).toEqual([
    { asset_id: "asset2", alt: "kitchen", caption: "", is_illustration: true },
    { asset_id: "asset1", alt: "Living room", caption: "Morning sun", is_illustration: true },
  ]);
  await page.getByRole("button", { name: "Sửa", exact: true }).click();
  await expect(page.getByLabel("Mô tả ảnh 1", { exact: true })).toHaveValue("kitchen");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  // Resizing animates the staff sidebar/main layout; assert its settled geometry.
  await expect.poll(async () => {
    const uploadButton = await page.locator(".media-upload").boundingBox();
    return uploadButton.x + uploadButton.width;
  }).toBeLessThanOrEqual(390);
  await page.screenshot({ path: "../data/media-editor-mobile.png", fullPage: true });
  await page.getByRole("button", { name: "Bỏ ảnh 1", exact: true }).click();
  await page.getByRole("button", { name: "Bỏ ảnh 1", exact: true }).click();
  await page.getByRole("button", { name: "Lưu bất động sản", exact: true }).click();
  await expect.poll(() => state.saves.length).toBe(2);
  expect(state.saves[1].media).toEqual([]);
});

test("standalone house keeps unknown bedrooms and apartment floor empty", async ({ page }) => {
  const state = await mock(page);
  await page.goto("/staff/properties");
  await page.getByRole("button", {name:"Thêm bất động sản",exact:true}).click();
  await page.getByLabel("Loại bất động sản", {exact:true}).selectOption("HOUSE");
  await page.locator("#unit-id").fill("HN-HOUSE");
  await page.getByLabel("Tiêu đề", {exact:true}).fill("Nhà Cầu Giấy");
  await page.getByRole('button', {name:'Thành phố',exact:true}).click();
  await page.getByRole('option', {name:'Thành phố Hà Nội',exact:true}).click();
  await page.getByRole('button', {name:'Quận / huyện',exact:true}).click();
  await page.getByRole('option', {name:'Quận Cầu Giấy',exact:true}).click();
  await page.getByLabel("Số tầng của nhà", {exact:true}).fill("4");
  await page.getByLabel("Hướng cửa", {exact:true}).selectOption("SE");
  await page.getByRole("button", {name:"Lưu bất động sản",exact:true}).click();
  await expect.poll(() => state.saves.length).toBe(1);
  expect(state.saves[0]).toMatchObject({property_type:"HOUSE",project_id:null,bedrooms:null,floor:null,storeys:4,balcony:null,entrance_direction:"SE",availability:"UNKNOWN",published:false});
});

test("completion retry does not upload twice and blocks premature save", async ({ page }) => {
  const state = await mock(page, { failCompletion: true });
  await page.goto("/staff/properties");
  await page.getByRole("button", { name: "Sửa", exact: true }).click();
  await page.getByLabel("Tải ảnh lên Ảnh bất động sản").setInputFiles({ name: "room.png", mimeType: "image/png", buffer: png });
  await expect(page.locator("#hm-page-content").getByRole("alert")).toContainText("Dịch vụ ảnh");
  await expect(page.getByRole("button", { name: "Lưu bất động sản", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Thử lại ảnh lỗi", exact: true }).click();
  await expect(page.getByLabel("Mô tả ảnh 1", { exact: true })).toHaveValue("room");
  await expect(page.getByRole("button", { name: "Lưu bất động sản", exact: true })).toBeEnabled();
  expect(state.uploads).toBe(1);
  expect(state.signatures).toBe(1);
  expect(state.completions).toBe(2);
});

test("project cover and description persist and reload from the saved library asset", async ({ page }) => {
  const state = await mock(page);
  await page.goto("/staff/projects");
  await page.getByRole("button", { name: "Sửa", exact: true }).click();
  await page.getByRole("button", { name: "Thư viện ảnh", exact: true }).click();
  await page.getByRole("button", { name: "Chọn ảnh library1", exact: true }).click();
  await page.getByLabel("Mô tả ảnh 1", { exact: true }).fill("Project exterior");
  await page.getByRole("button", { name: "Lưu dự án", exact: true }).click();
  await expect.poll(() => state.projectSaves.length).toBe(1);
  expect(state.projectSaves[0].cover.asset_id).toBe("library1");
  expect(state.projectSaves[0].cover.alt).toBe("Project exterior");
  await page.reload();
  await page.getByRole("button", { name: "Sửa", exact: true }).click();
  await expect(page.getByLabel("Mô tả ảnh 1", { exact: true })).toHaveValue("Project exterior");
  await expect(page.getByRole("img", { name: "Project exterior", exact: true })).toHaveAttribute("src", /res.cloudinary.com/);
  expect(await page.locator('img[src^="/properties/"]').count()).toBe(0);
});
