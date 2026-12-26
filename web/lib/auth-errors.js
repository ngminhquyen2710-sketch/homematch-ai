// Thong bao loi dang nhap / xac thuc 2 lop cho NGUOI DUNG bang tieng Viet.
// Backend giu nguyen chuoi tieng Anh (API va test e2e dua vao do); giao dien dich tai day.
const KNOWN = {
  'Credentials are unavailable': 'Tên đăng nhập hoặc mật khẩu không chính xác. Vui lòng kiểm tra lại.',
  'Link or credentials are unavailable': 'Tên đăng nhập hoặc mật khẩu không chính xác. Vui lòng kiểm tra lại.',
  'Identity is unavailable': 'Tài khoản không khả dụng. Vui lòng liên hệ quản trị viên.',
  'MFA verification failed': 'Mã xác thực không đúng hoặc đã hết hạn. Vui lòng nhập lại mã mới.',
  'MFA challenge is unavailable': 'Phiên xác thực đã hết hạn. Vui lòng đăng nhập lại.',
  'MFA is already enrolled': 'Tài khoản đã bật xác thực hai lớp. Vui lòng nhập mã từ ứng dụng xác thực.',
  'Sign in again': 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.',
  'Membership changed; sign in again': 'Quyền truy cập của tài khoản vừa thay đổi. Vui lòng đăng nhập lại.',
  'Reauthentication is required': 'Vui lòng đăng nhập lại để tiếp tục.',
  'Workspace authority changed': 'Quyền truy cập của tài khoản vừa thay đổi. Vui lòng đăng nhập lại.',
  'Workspace is unavailable': 'Không tìm thấy không gian làm việc của tài khoản.',
  'Identity lifecycle is not enabled': 'Hệ thống đăng nhập tạm thời chưa sẵn sàng. Vui lòng thử lại sau.',
  'Identity security configuration is unavailable': 'Hệ thống đăng nhập tạm thời chưa sẵn sàng. Vui lòng thử lại sau.',
};

const BY_STATUS = {
  400: 'Thông tin đăng nhập chưa hợp lệ. Vui lòng kiểm tra lại.',
  401: 'Tên đăng nhập hoặc mật khẩu không chính xác. Vui lòng kiểm tra lại.',
  403: 'Tài khoản không có quyền truy cập trang này.',
  404: 'Không tìm thấy tài khoản hoặc không gian làm việc.',
  409: 'Trạng thái tài khoản vừa thay đổi. Vui lòng tải lại trang và thử lại.',
  422: 'Thông tin đăng nhập chưa hợp lệ. Vui lòng kiểm tra lại.',
};
const DEFAULT = 'Không thể đăng nhập lúc này. Vui lòng thử lại sau.';

// Chuoi co chu cai nhung khong co dau tieng Viet -> coi la tieng Anh, khong hien nguyen van cho nguoi dung
const VIETNAMESE = /[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]/i;

export function authErrorMessage(error, fallback = DEFAULT) {
  const message = (error?.message || '').trim();
  if (KNOWN[message]) return KNOWN[message];
  if (message && VIETNAMESE.test(message)) return message;  // da la tieng Viet (vd 429, mat ket noi)
  if (error?.status >= 500) return 'Hệ thống đang bận. Vui lòng thử lại sau ít phút.';
  return BY_STATUS[error?.status] || fallback;
}
