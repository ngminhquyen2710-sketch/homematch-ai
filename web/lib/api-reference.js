export const apiItems = [
  {slug:'authentication',title:'Xác thực và scope',keywords:'Bearer key khóa'},
  {slug:'inventory',title:'Tin đăng và import',keywords:'properties inventory đồng bộ'},
  {slug:'search',title:'Tìm kiếm cấu trúc',keywords:'constraint candidate'},
  {slug:'analysis',title:'Phân tích và công việc',keywords:'analyses jobs idempotency'},
  {slug:'usage',title:'Sử dụng và số dư',keywords:'action usage quota'},
  {slug:'errors',title:'Lỗi, retry và phiên bản',keywords:'409 429 Retry-After'},
];
export const endpointGroups = {inventory:['/properties','/imports'],search:['/search'],analysis:['/analyses','/jobs'],usage:['/usage']};
