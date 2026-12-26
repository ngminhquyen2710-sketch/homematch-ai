import { agencyApiBase } from './agency.js';
import { requestJson } from './request.js';

export async function api(path, method = "GET", body, token, role, options = {}) {
  const extraHeaders = {};
  if (token) extraHeaders["Authorization"] = "Bearer " + token;
  if (role) extraHeaders["X-HomeMatch-Role"] = role;

  const publicRoute = /^\/(catalog|projects|properties|customer|conversations|result|feedback|capabilities)(\/|\?|$)/.test(path);
  // A staff tab uses its verified workspace; a buyer tab stays a buyer even
  // when the same browser also has an authenticated staff cookie.
  if (publicRoute && !role) {
    const current = typeof window === 'undefined' ? '' : window.location.pathname;
    extraHeaders['X-HomeMatch-Role'] = /^\/(staff|workspace)(\/|$)/.test(current) ? 'SALE' : 'CUSTOMER';
  }
  return requestJson((publicRoute ? agencyApiBase(options.agencySlug) : '/api/hm') + path, {
    method, credentials: "same-origin", cache: "no-store",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    signal: options.signal,
    headers: { "Content-Type": "application/json", "X-HomeMatch": "1", ...extraHeaders, ...options.headers }
  }, options);
}

export const formatMoneyNumber = value => new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(value);
export const money = value => `${formatMoneyNumber(value)} VNĐ`;

export function formatBillion(value, digits = 2) {
  if (!value || isNaN(value)) return "Liên hệ";
  const num = Number(value);
  if (num >= 1_000_000_000) {
    const val = new Intl.NumberFormat("en-US", { maximumFractionDigits: digits }).format(num / 1_000_000_000);
    return `${val} tỷ VNĐ`;
  }
  if (num >= 1_000_000) {
    return `${new Intl.NumberFormat("en-US", { maximumFractionDigits: digits }).format(num / 1_000_000)} triệu VNĐ`;
  }
  return money(value);
}

export function formatPerM2(price, area) {
  if (!price || !area || isNaN(price) || isNaN(area)) return "";
  const perM2 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 }).format(Number(price) / Number(area) / 1_000_000);
  return `~${perM2} tr/m²`;
}

export function formatArea(area, digits = 1) {
  if (area === undefined || area === null || isNaN(area)) return "";
  const num = Number(area);
  return `${num.toFixed(digits)} m²`;
}

export const labels = {
  budget: "Ngân sách trần", bedrooms: "Số phòng ngủ tối thiểu", min_area: "Diện tích tối thiểu",
  min_floor: "Tầng thấp nhất", max_floor: "Tầng cao nhất", balcony: "Hướng ban công",
  project_ids: "Dự án", pool: "Hồ bơi", park: "Công viên", school: "Trường học",
  gym: "Gym", supermarket: "Siêu thị", parking: "Chỗ đậu xe", playground: "Khu vui chơi trẻ em",
  high_floor: "Tầng từ 15", east: "Hướng Đông", view: "Tầm nhìn", amenities: "Tiện ích",
  DRAFT: "Bản nháp", AWAITING_REVIEW: "Chờ duyệt", RELEASED: "Đã phát hành",
  FOLLOW_UP_REQUESTED: "Cần trao đổi tiếp", NEEDS_CLARIFICATION: "Cần làm rõ", CLOSED: "Đã đóng",
  AVAILABLE: "Còn trống", HELD: "Đang giữ chỗ", SOLD: "Đã bán",
  N: "Bắc", S: "Nam", E: "Đông", W: "Tây"
};

export const emptyProfile = {
  budget: null, bedrooms: null, min_area: null, project_ids: [], min_floor: null, max_floor: null,
  balcony: null, must_amenities: [], preferences: [], unknown: [], unresolved_hard: [],
  loan_requested: false, cash: null, annual_rate_pct: null, months: null
};
