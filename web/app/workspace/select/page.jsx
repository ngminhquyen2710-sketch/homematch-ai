"use client";
import { useStaff } from '../../../components/StaffShell';
export default function Page() {
  const { user } = useStaff();
  return <section className="workspace-card"><h1>Chọn đại lý</h1>
    {user?.memberships?.length ? <p>Chọn đại lý hiện hành ở thanh điều hướng để tiếp tục. Quyền truy cập được kiểm tra riêng cho mỗi đại lý.</p> :
      <p>Tài khoản chưa có đại lý đang hoạt động. Hãy sử dụng lời mời đã xác minh hoặc liên hệ người quản lý đại lý.</p>}
  </section>;
}
