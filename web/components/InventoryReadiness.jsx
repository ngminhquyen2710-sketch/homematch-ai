"use client";
import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import './consultation-workflow.css';

export default function InventoryReadiness({user,properties,onVerified}) {
  const [data,setData]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [owner,setOwner]=useState(''),[hours,setHours]=useState(''),[property,setProperty]=useState('');
  const [checkedAt,setCheckedAt]=useState(''),[note,setNote]=useState(''),[notice,setNotice]=useState('');
  const errorRef=useRef(null),lock=useRef(false);
  const load=async()=>{const result=await api('/staff/inventory-readiness');setData(result);return result;};
  useEffect(()=>{load().then(result=>{setOwner(result.source_owner || '');setHours(result.freshness_hours ?? '');}).catch(err=>setError(err.message));},[]);
  useEffect(()=>{if(error)errorRef.current?.focus();},[error]);
  const run=async task=>{if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await task();await load();}catch(err){setError(err.message);}finally{lock.current=false;setBusy(false);}};
  const selected=properties.find(item=>item.id===property);
  return <details className="consultation-workflow"><summary>Kiểm tra nguồn và độ mới của kho nhà</summary>
    {error && <p role="alert" ref={errorRef} tabIndex={-1}>{error} <button type="button" onClick={()=>run(load)}>Tải lại kiểm tra kho</button></p>}
    {!data?<p role="status">Đang kiểm tra kho nhà…</p>:<>
      <p>{data.ready?'Dữ liệu nguồn còn hiệu lực để sẵn sàng phục vụ quy trình tư vấn.':'Kho nhà chưa sẵn sàng cho tư vấn.'} {data.verified_count} / {data.available_count} căn còn bán đã được kiểm tra đúng phiên bản và còn hạn.</p>
      {data.blockers.map(text=><p key={text}>{text}</p>)}
      <p>Thời hạn kiểm tra do đơn vị quy định. Mọi thay đổi dữ liệu căn hộ đều yêu cầu kiểm tra lại; hệ thống không tự động xác nhận dữ liệu nhập từ nguồn bên ngoài.</p>
      {user?.role==='ADMIN' && <form onSubmit={e=>{e.preventDefault();run(async()=>{await api('/staff/inventory-source-policy','PUT',{version:data.version,source_owner:owner,freshness_hours:Number(hours)});setNotice('Đã lưu người phụ trách và thời hạn kiểm tra nguồn.');});}}>
        <fieldset disabled={busy}><legend>Chính sách nguồn của đơn vị</legend>
          <label>Người phụ trách nguồn<select className="staff-input" required value={owner} onChange={e=>setOwner(e.target.value)}><option value="">Chọn người đang hoạt động</option>{data.owners.map(item=><option key={item.id} value={item.id}>{item.username}</option>)}</select></label>
          <label>Thời hạn kiểm tra được thống nhất (giờ)<input className="staff-input" type="number" required min={1} max={8760} value={hours} onChange={e=>setHours(e.target.value)} /></label>
          <button className="staff-btn staff-btn-secondary">Lưu chính sách nguồn</button>
        </fieldset>
      </form>}
      {data.source_owner===user?.id && <form onSubmit={e=>{e.preventDefault();run(async()=>{await api(`/staff/properties/${encodeURIComponent(property)}/verify-source`,'POST',{version:selected.version,verified_at:new Date(checkedAt).toISOString(),note});onVerified?.();setNotice('Đã ghi nhận kiểm tra dữ kiện nguồn cho phiên bản này.');});}}>
        <fieldset disabled={busy || !data.configured}><legend>Ghi nhận việc kiểm tra nguồn thực tế</legend>
          <label>Căn nhà trong trang danh sách hiện tại<select className="staff-input" required value={property} onChange={e=>setProperty(e.target.value)}><option value="">Chọn căn cần kiểm tra</option>{properties.map(item=><option value={item.id} key={item.id}>{item.title || item.id} · {item.id} · phiên bản {item.version}</option>)}</select></label>
          {selected && <p>Nguồn: {selected.source_provider || 'chưa ghi'} · Mã tin: {selected.source_listing_id || 'chưa ghi'}. Kiểm tra giá, tình trạng còn bán và các điều kiện nhà với nguồn trước khi lưu.</p>}
          <label>Thời gian đã kiểm tra nguồn (giờ địa phương của thiết bị)<input className="staff-input" type="datetime-local" required value={checkedAt} onChange={e=>setCheckedAt(e.target.value)} /></label>
          <label>Bằng chứng kiểm tra và điểm cần lưu ý<textarea className="staff-textarea" required minLength={10} maxLength={1000} value={note} onChange={e=>setNote(e.target.value)} /></label>
          <button className="staff-btn staff-btn-primary" disabled={!selected}>Ghi nhận đã kiểm tra nguồn</button>
        </fieldset>
      </form>}
    </>}
    {notice && <p role="status">{notice}</p>}
  </details>;
}
