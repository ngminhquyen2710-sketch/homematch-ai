export const withinPath = (path, prefix) => path === prefix || path.startsWith(`${prefix}/`);
export function isAgencyPath(path) {
  if (withinPath(path, '/demo/explore')) return false;
  return ['/agency', '/for-agencies', '/docs', '/developers', '/pricing', '/demo', '/onboarding'].some(prefix => withinPath(path, prefix));
}
export const demoLinks = [['/', 'Trang chủ'], ['/homes', 'Căn hộ'], ['/chat', 'Tư vấn trực tuyến'], ['/about', 'Giới thiệu']];
export const agencyLinks = [['/agency', 'Tổng quan'], ['/for-agencies', 'Đại lý'], ['/pricing', 'Gói dịch vụ'], ['/docs', 'Hướng dẫn'], ['/demo', 'Demo']];
