"use client";

import { useState } from 'react';
import { api } from '../../../lib/api';
import { dateLabel, ResourceState, useMutation, useResource } from '../../../components/Workspace';

export default function OffboardingPage() {
  const resource = useResource('/workspace/billing');
  const mutation = useMutation(resource.reload);
  const [password, setPassword] = useState('');
  const [reason, setReason] = useState('');
  const [operator, setOperator] = useState('');
  const [result, setResult] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const data = resource.data;
  const term = data?.terms?.slice().sort((a,b) => new Date(b.ends_at)-new Date(a.ends_at))[0];
  const selfService = !term || new Date(data?.server_time) < new Date(term.read_until);
  async function run(path, body) {
    setResult(null);
    const value = await mutation.run(() => api(path, 'POST', body));
    setPassword('');
    if (value) setResult(value);
  }
  return <section className="workspace-card"><h2>Xuất dữ liệu và kết thúc dịch vụ</h2>
    <ResourceState resource={resource}/>
    {data && <>
      <p>Kỳ đã thanh toán kết thúc: {dateLabel(term?.ends_at)}. Thao tác thủ công đến {dateLabel(term?.manual_until)};
        đọc và tự xuất đến {dateLabel(term?.read_until)}; đủ điều kiện xóa từ {dateLabel(term?.delete_after)}.</p>
      <p>Các mốc thời gian được tính từ cuối kỳ dịch vụ. Hủy gia hạn giữ nguyên thời gian của kỳ đã thanh toán.</p>
      {data.billing_role === 'OWNER' ? <>
        <label>Mật khẩu xác nhận<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)}/></label>
        {selfService && <button disabled={mutation.busy || !password} onClick={()=>run('/workspace/exports',{password,scope:'agency_data'})}>Tạo tệp xuất dữ liệu</button>}
        <label>Lý do yêu cầu<input value={reason} maxLength={500} onChange={e=>setReason(e.target.value)}/></label>
        <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> Tôi muốn hủy các lần gia hạn tương lai.</label>
        {selfService && <button disabled={mutation.busy || !password || !confirmed || !reason || !data.subscription}
          onClick={()=>run('/workspace/closure',{password,version:data.subscription.version,reason})}>Hủy gia hạn và xem lộ trình đóng dịch vụ</button>}
        {!selfService && <>
          <p>Đã hết thời hạn tự xuất dữ liệu. Trước thời điểm xóa hệ thống, Owner có thể cấp quyền hỗ trợ xuất dữ liệu cho Operator được chỉ định (hiệu lực tối đa 15 phút).</p>
          <label>ID operator đã xác minh<input value={operator} onChange={e=>setOperator(e.target.value)} placeholder="UUID của operator phụ trách"/></label>
          <button disabled={mutation.busy || !password || !reason || !operator}
            onClick={()=>run('/workspace/billing/support/approve',{password,operator_id:operator,scope:'SUPPORT_EXPORT',minutes:15,reason})}>Duyệt quyền xuất hỗ trợ</button>
        </>}
        {result?.export_id && <p><a href={`/api/hm/workspace/exports/${result.export_id}`}>Tải bản xuất JSON</a> · hết hạn {dateLabel(result.expires_at)}.
          Liên kết tải xuống yêu cầu phiên đăng nhập Owner còn hiệu lực để bảo mật.</p>}
        {result?.id && <p role="status">Quyền hỗ trợ: {result.id}. Operator phải còn MFA hợp lệ khi xuất và tải.</p>}
        {result?.cancel_at_term_end && <p role="status">Đã hủy gia hạn tự động. Chu kỳ dịch vụ đã thanh toán vẫn duy trì đầy đủ quyền lợi.</p>}
      </> : <p>Owner xác minh mật khẩu để xuất dữ liệu, yêu cầu hỗ trợ hoặc kết thúc dịch vụ.</p>}
    </>}{mutation.notice}
  </section>;
}
