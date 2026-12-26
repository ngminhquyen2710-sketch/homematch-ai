"use client";
import { useState } from 'react';
import { api } from '../../../lib/api';
import { dateLabel, ResourceState, useMutation, useResource } from '../../../components/Workspace';
const scopes=['inventory:read','inventory:write','search:read','analysis:write','analysis:read','jobs:read','usage:read'];

export default function Page() {
  const resource=useResource('/workspace/api-keys'); const mutation=useMutation(resource.reload);
  const [secret,setSecret]=useState(null); const [password,setPassword]=useState(''); const [name,setName]=useState('');
  const [expiry,setExpiry]=useState(''); const [cap,setCap]=useState(''); const [chosen,setChosen]=useState(['inventory:read','search:read']);
  const [overlap,setOverlap]=useState(3600); const [selected,setSelected]=useState(''); const [action,setAction]=useState('rotate');
  async function reveal(task){ setSecret(null); try { const result=await task(); setSecret(result.key); return result; } finally {setPassword('');} }
  return <section className="workspace-card"><h2>Khóa cho backend đại lý</h2><ResourceState resource={resource}/>
    <p>Giữ khóa ở máy chủ của bạn. Không đưa vào trình duyệt, mã nguồn công khai hoặc localStorage. Mỗi khóa chỉ hiển thị bí mật một lần.</p>
    {secret && <div role="status"><p>Lưu bí mật này trong kho bí mật của backend trước khi đóng.</p><p className="workspace-secret">{secret}</p><button onClick={()=>setSecret(null)}>Đã lưu — ẩn bí mật</button></div>}
    {resource.data && <><ul className="workspace-list">{resource.data.items.map(row=><li key={row.id}><h3>{row.name}</h3><p>{row.public_prefix} · {row.environment} · {row.state} · hết hạn {dateLabel(row.expires_at)}</p>
      <p>Quyền: {row.scopes.join(', ')}. Giới hạn mỗi kỳ: {row.action_cap_per_term ?? 'Trong số dư chung'}. Nhóm {row.family_id}</p>
      {row.term_used != null && <p>Sổ cái của cả nhóm trong kỳ: đã dùng {row.term_used} · đang giữ {row.term_reserved}. Đặt lại: {dateLabel(resource.data.resets_at)}.</p>}</li>)}</ul>
      {!resource.data.items.length && <p>Chưa có khóa API.</p>}
      <form className="workspace-form" onSubmit={e=>{e.preventDefault();mutation.run(()=>reveal(()=>api('/workspace/api-keys','POST',{name,scopes:chosen,expires_at:new Date(expiry).toISOString(),action_cap_per_term:cap===''?null:Number(cap),password})));}}>
        <h3>Tạo khóa với quyền tối thiểu</h3><label>Tên khóa<input required maxLength={100} value={name} onChange={e=>setName(e.target.value)}/></label>
        <fieldset><legend>Quyền backend</legend>{scopes.map(scope=><label key={scope}><input type="checkbox" checked={chosen.includes(scope)} onChange={e=>setChosen(e.target.checked?[...chosen,scope]:chosen.filter(s=>s!==scope))}/>{scope}</label>)}</fieldset>
        <label>Hết hạn (giờ máy của bạn; tối đa một năm)<input type="datetime-local" required value={expiry} onChange={e=>setExpiry(e.target.value)}/></label>
        <label>Action mỗi kỳ (trống: dùng trong số dư chung)<input type="number" min="0" value={cap} onChange={e=>setCap(e.target.value)}/></label>
        <label>Mật khẩu hiện tại<input type="password" required maxLength={200} autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)}/></label>
        <button disabled={mutation.busy || !chosen.length}>Tạo khóa</button>
      </form>
      <form className="workspace-form" onSubmit={e=>{e.preventDefault();mutation.run(()=> action==='rotate' ? reveal(()=>api(`/workspace/api-keys/${selected}/rotate`,'POST',{overlap_seconds:Number(overlap),password})) : api(`/workspace/api-keys/${selected}`,'DELETE'));}}>
        <h3>Luân chuyển hoặc thu hồi</h3><label>Khóa<select required value={selected} onChange={e=>setSelected(e.target.value)}><option value="">Chọn khóa</option>{resource.data.items.map(row=><option key={row.id} value={row.id}>{row.name} · {row.public_prefix}</option>)}</select></label>
        <label>Thao tác<select value={action} onChange={e=>setAction(e.target.value)}><option value="rotate">Luân chuyển</option><option value="revoke">Thu hồi ngay</option></select></label>
        {action==='rotate' && <><label>Thời gian chồng lấp (giây, tối đa 86400)<input type="number" min="0" max="86400" required value={overlap} onChange={e=>setOverlap(e.target.value)}/></label><label>Mật khẩu hiện tại<input type="password" required maxLength={200} autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)}/></label></>}
        <p>Luân chuyển giữ cùng nhóm và giới hạn. Thu hồi làm dừng quyền thực thi của các job dùng khóa này.</p><button disabled={mutation.busy || !selected}>{action==='rotate'?'Luân chuyển khóa':'Thu hồi khóa đã chọn'}</button>
      </form>{mutation.notice}<button onClick={resource.reload} disabled={resource.loading}>Tải lại danh sách</button>
    </>}
  </section>;
}
