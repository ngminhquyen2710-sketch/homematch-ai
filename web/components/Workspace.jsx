"use client";

import { createContext, useCallback, useContext, useEffect, useState, useRef } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { api } from '../lib/api';
import StaffShell from './StaffShell';
import { useStaff } from './StaffShell';

const WorkspaceContext = createContext(null);
export const useWorkspace = () => useContext(WorkspaceContext);
export const dateLabel = value => value ? new Date(value).toLocaleString('vi-VN') : 'Chưa có';
export const amountLabel = value => value == null ? 'Chưa có quyền hạn' : new Intl.NumberFormat('vi-VN').format(value);

export function useResource(path) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setLoading(true); setError(null); setData(null);
    if (!path) { setLoading(false); return; }
    api(path, 'GET', undefined, undefined, undefined, { signal: controller.signal }).then(value => { if (active) setData(value); })
      .catch(value => { if (active) setError(value); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [path, revision]);
  return { data, error, loading, reload };
}

export function ResourceState({ resource }) {
  if (!resource) return null;
  if (resource.loading) return <p role="status">Đang tải dữ liệu…</p>;
  if (resource.error) return <div role="alert"><p>{resource.error.message}</p>
    {resource.error.status === 401 ? <Link href="/staff/login">Đăng nhập</Link> : <button onClick={resource.reload}>Thử tải lại</button>}
  </div>;
  return null;
}

export function WorkspaceShell({ children }) {
  return <StaffShell><WorkspaceContent>{children}</WorkspaceContent></StaffShell>;
}
function WorkspaceContent({ children }) {
  const { user } = useStaff();
  const resource = useResource(user?.membership_id ? '/workspace' : null);
  const path = usePathname();
  return <WorkspaceContext.Provider value={resource}>
    {path !== '/workspace/select' && path !== '/workspace/ai' && <header className="workspace-heading"><div><p className="workspace-eyebrow">ĐẠI LÝ HIỆN HÀNH</p>
      <h1>{resource.data?.tenant.name || user?.tenant_name || 'Không gian đại lý'}</h1>
      <p>Quản lý dịch vụ, quyền truy cập và mức sử dụng của đội ngũ.</p>
    </div>{resource.data && <div className="hm-workspace-status"><span>{resource.data.tenant.environment}</span><span>{resource.data.membership.role}</span><span>{resource.data.tenant.state}</span></div>}</header>}
    {/* Each panel authorizes separately; restricted billing survives discovery failure. */}
    {children}
  </WorkspaceContext.Provider>;
}

export function UsageNumbers({ data }) {
  return <>
    {data.shared ? <dl className="workspace-stats">{[['granted','Được cấp'],['used','Đã dùng'],['reserved','Đang giữ / chưa rõ'],['available','Còn dùng chung']].map(([key,label]) =>
      <div key={key}><dt>{label}</dt><dd>{amountLabel(data.shared[key])}</dd></div>)}</dl> : <p>Chưa có số dư khả dụng: {data.read_reason}</p>}
    <p>Đội ngũ sử dụng chung số dư đại lý. Không cần phân bổ credits cho từng nhân viên.</p>
    <p>Kỳ hiện tại kết thúc: {dateLabel(data.resets_at)}. Top-up giữ ngày hết hạn riêng.</p>
    {data.blocking_reason && <p role="status">Chưa thể phân tích AI: {data.blocking_reason}. Bạn vẫn có thể thao tác thủ công trong thời hạn truy cập.</p>}
    <p className="workspace-muted">Dữ liệu sổ cái lúc {dateLabel(data.server_time)}. Sandbox dùng ngân sách nền tảng có giới hạn; không phải số dư trả phí.</p>
  </>;
}

export function OverviewPanel() {
  const resource = useWorkspace();
  if (!resource?.data) return <section className="workspace-card"><ResourceState resource={resource} /></section>;
  const data = resource.data;
  if (!data.permissions.ai_manage) return <section className="workspace-card"><h2>Không gian làm việc</h2><p>Tiếp tục tư vấn khách hàng. Quản trị viên quản lý dịch vụ AI và số dư của đại lý.</p><Link href="/staff/chat">Mở chat tư vấn</Link></section>;
  return <><section className="workspace-card"><h2>Mức sử dụng dịch vụ</h2><UsageNumbers data={data.usage} />
    <button onClick={resource.reload}>Làm mới số liệu</button></section>
    <section className="workspace-card"><h2>Hạn mức quản lý</h2><dl className="workspace-stats">
      {['listings','memberships'].map((key, index) => <div key={key}><dt>{['Tin cấu trúc','Thành viên đang hoạt động'][index]}</dt>
        <dd>{amountLabel(data.counts[key])} / {amountLabel(data.capacity[key])}</dd></div>)}
    </dl><p>Hạn mức đến từ kỳ hoặc cửa sổ thiết lập đã xác minh. Thanh toán lần đầu và kích hoạt kỳ là hai bước riêng.</p>
    {data.permissions.billing_manage && <Link href="/workspace/billing">Xem đơn hàng và kích hoạt</Link>}</section>
    <section className="workspace-card hm-workspace-next"><div><p className="workspace-eyebrow">TIẾP TỤC CÔNG VIỆC</p><h2>Thiết lập và vận hành</h2><p>Chọn công việc theo quyền hiện hành. Số liệu phía trên lấy từ máy chủ, không phải minh họa.</p></div><div className="hm-workspace-shortcuts"><Link href="/onboarding">Kiểm tra checklist thiết lập →</Link>{data.permissions.team_read && <Link href="/workspace/team">Xem đội ngũ →</Link>}<Link href="/docs">Tra cứu hướng dẫn →</Link></div></section></>;
}

export function UsagePanel() {
  const { user } = useStaff();
  if (!user?.permissions?.ai_manage) return <section className="workspace-card"><h2>Hỗ trợ AI</h2><p>Quản trị viên quản lý số dư của đại lý. Bạn sẽ nhận thông báo trong cuộc trò chuyện nếu hỗ trợ AI tạm thời không khả dụng.</p><Link href="/staff/chat">Tiếp tục tư vấn</Link></section>;
  return <AdminUsagePanel />;
}

function AdminUsagePanel() {
  const resource = useResource('/workspace/usage');
  return <section className="workspace-card"><h2>Số dư chung của đại lý</h2><ResourceState resource={resource} />
    {resource.data && <UsageNumbers data={resource.data} />}<button disabled={resource.loading} onClick={resource.reload}>Làm mới</button>
    <p>Chỉ phân tích AI được xác nhận và trả về kết quả hợp lệ mới trừ một action. Tìm theo tiêu chí cấu trúc, hội thoại và kết quả thủ công không trừ action.</p></section>;
}

export function useMutation(reload) {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);
  async function run(task) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true); setMessage(null);
    try { const value = await task(); setMessage({ text: 'Đã cập nhật.', error: false }); reload?.(); return value; }
    catch (error) { setMessage({ text: error.status === 409 ? `Dữ liệu hoặc điều kiện đã thay đổi. Tải lại và kiểm tra trước khi thử tiếp. ${error.message}` : error.message, error: true }); }
    finally { lock.current = false; setBusy(false); }
  }
  return { busy, run, notice: message && <p role={message.error ? 'alert' : 'status'}>{message.text}</p> };
}
