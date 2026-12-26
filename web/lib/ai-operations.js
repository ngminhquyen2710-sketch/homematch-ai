import { api } from "./api";

export const staffHome = user => {
  if (typeof user === 'string') return user === 'DEV' ? '/dev/ai-logs' : user === 'SALE' ? '/staff/chat' : '/staff';
  if (user?.platform_roles?.includes('OPERATOR')) return '/platform';
  if (user?.platform_roles?.includes('DEV') || user?.role === 'DEV') return '/dev/ai-logs';
  if (user?.tenant_mode && !user.membership_id) return '/workspace/select';
  if (user?.role === 'SALE') return user.sales_capability === false ? '/staff/usage' : '/staff/chat';
  return user?.tenant_mode ? '/workspace' : '/staff';
};
export const dateTime = value => value ? new Date(value).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" }) : "Chưa có dữ liệu";
export const percentage = metric => metric?.value == null ? "—" : `${(metric.value * 100).toFixed(1)}%`;

// Each document view receives one ID. No persistent tracking identifier is stored in the browser.
let viewId;
export function pageViewId() {
  if (!viewId) viewId = crypto.randomUUID();
  return viewId;
}
export function trackAiEvent(name, target) {
  return api("/analytics/events", "POST", { events: [{ id: crypto.randomUUID(), name,
    ...target, page_view_id: pageViewId(), occurred_at: new Date().toISOString() }] }, undefined,
    target.trace_id ? "SALE" : "CUSTOMER").catch(() => {});
}
