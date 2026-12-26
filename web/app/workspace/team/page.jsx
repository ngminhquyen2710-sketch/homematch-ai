"use client";
import { useState } from 'react';
import { api } from '../../../lib/api';
import { dateLabel, ResourceState, useMutation, useResource } from '../../../components/Workspace';

function MemberEditor({ row, reload }) {
  const [edit, setEdit] = useState(row);
  const mutation = useMutation(reload);
  return <form className="workspace-form" onSubmit={event => { event.preventDefault(); mutation.run(() => api(`/workspace/team/${row.id}`, 'PATCH', {
    version: row.version, role: edit.role, state: edit.state, billing_manage: edit.billing_manage, key_manage: edit.key_manage,
    sales_capability: edit.sales_capability, personal_action_cap: edit.personal_action_cap === '' ? null : edit.personal_action_cap == null ? null : Number(edit.personal_action_cap)
  })); }}>
    <label>Vai trò<select value={edit.role} onChange={e=>setEdit({...edit,role:e.target.value})}><option>SALE</option><option>ADMIN</option></select></label>
    <label>Trạng thái<select value={edit.state} onChange={e=>setEdit({...edit,state:e.target.value})}><option>ACTIVE</option><option>REVOKED</option></select></label>
    {[['billing_manage','Quản lý thanh toán'],['sales_capability','Tư vấn và phân tích']].map(([key,label])=><label key={key}><input type="checkbox" checked={edit[key]} onChange={e=>setEdit({...edit,[key]:e.target.checked})}/>{label}</label>)}
    <label>Hạn mức Action cá nhân mỗi kỳ (để trống nếu dùng chung số dư)<input type="number" min="0" value={edit.personal_action_cap ?? ''} onChange={e=>setEdit({...edit,personal_action_cap:e.target.value})}/></label>
    <p>Khi thay đổi quyền, các phiên đăng nhập hiện tại của thành viên sẽ được cập nhật lại. Vai trò Owner được chuyển giao theo quy trình bảo mật riêng.</p>
    {mutation.notice}<button disabled={mutation.busy}>Lưu quyền thành viên</button>
  </form>;
}

export default function Page() {
  const resource = useResource('/workspace/team');
  const mutation = useMutation(resource.reload);
  const [email,setEmail]=useState(''); const [role,setRole]=useState('SALE');
  return <><section className="workspace-card"><h2>Đội ngũ quản lý</h2><ResourceState resource={resource}/>
    {resource.data && <><p>Danh sách thành viên quản trị dịch vụ. Khách hàng cuối vẫn do hệ thống đại lý trực tiếp xác thực.</p>
      <ul className="workspace-list">{resource.data.items.map(row=><li key={row.id}><h3>{row.verified_email || 'Chưa xác minh email'}</h3><p>{row.role} · {row.state} · phiên bản {row.version}</p>
        {resource.data.can_write && row.role !== 'OWNER' && row.id !== resource.data.self_id && <details><summary>Điều chỉnh quyền</summary><MemberEditor key={`${row.id}:${row.version}`} row={row} reload={resource.reload}/></details>}</li>)}</ul>
      <form className="workspace-form" onSubmit={e=>{e.preventDefault();mutation.run(async()=>{await api('/workspace/invitations','POST',{email,role});setEmail('');});}}>
        <h3>Mời thành viên</h3><label>Email<input type="email" required maxLength={254} value={email} onChange={e=>setEmail(e.target.value)}/></label>
        <label>Vai trò<select value={role} onChange={e=>setRole(e.target.value)}><option>SALE</option><option>ADMIN</option></select></label>
        <p>Hệ thống sẽ gửi thư mời kích hoạt đến địa chỉ người nhận.</p>{mutation.notice}<button disabled={mutation.busy}>Gửi lời mời</button>
      </form><h3>Lời mời</h3>{resource.data.invitations.length ? <ul>{resource.data.invitations.map(row=><li key={row.id}>{row.email} · {row.intended_role} · {row.accepted_at ? 'Đã nhận' : `Hết hạn ${dateLabel(row.expires_at)}`}</li>)}</ul> : <p>Chưa có lời mời.</p>}
    </>}</section></>;
}
