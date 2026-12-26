"use client";

import { WorkspaceShell } from '../../../components/Workspace';
import { ReviewForm, reasonField } from '../../../components/PlatformUI';
import '../../../components/platform-workbench.css';
export default function Page() {
  return <WorkspaceShell><main className="pc-main"><h1>Phê duyệt hỗ trợ</h1><p>Chỉ chủ đại lý đã xác minh có thể cho phép người vận hành cụ thể xuất dữ liệu. Quyền hết hạn sau tối đa 15 phút; không cấp quyền chỉnh sửa nghiệp vụ.</p><ReviewForm title="Cho phép hỗ trợ có thời hạn" path="/workspace/support/approve" fields={[{
        name: 'operator_id',
        label: 'Mã người vận hành',
        hint: 'Yêu cầu người vận hành cung cấp mã tài khoản từ console.'
      }, {
        name: 'scope',
        label: 'Phạm vi',
        type: 'select',
        options: [['SUPPORT_EXPORT', 'Xuất dữ liệu hỗ trợ']]
      }, {
        name: 'minutes',
        label: 'Thời hạn (phút)',
        type: 'number',
        min: 1,
        max: 15,
        value: 15
      }, reasonField, {
        name: 'password',
        label: 'Mật khẩu để xác thực lại',
        type: 'password',
        maxLength: 200
      }]} build={v => ({
        ...v,
        minutes: Number(v.minutes)
      })} /></main></WorkspaceShell>;
}
