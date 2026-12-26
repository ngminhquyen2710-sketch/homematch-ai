"use client";
import {useState} from 'react';
import Link from 'next/link';
import {useResource,ResourceState} from './Workspace';
import AiTraceExplorer from './AiTraceExplorer';
import PlatformAiPolicyForm from './PlatformAiPolicyForm';
import AiControlFlow from './AiControlFlow';
import s from './PlatformConsole.module.css';

export default function PlatformAiOperations({data,busy,mutate}) {
  const [pages,setPages]=useState([null]),[tenant,setTenant]=useState('');
  const roster=useResource('/platform/tenants'+(pages.at(-1)?'?cursor='+pages.at(-1):''));
  const selected=tenant||roster.data?.items?.[0]?.id;
  return <>
    <section className={s.aiIntro}><div><h2>AI đi qua những kiểm soát nào?</h2><p>Một lượt sử dụng được kiểm tra quyền, chính sách và ngân sách trước khi gọi nhà cung cấp. Traces mô tả quá trình; receipts xác nhận chi phí.</p></div><AiControlFlow className={s.desktopFlow}/><AiControlFlow vertical className={s.mobileFlow}/></section>
    <div className={s.aiLayout}><section className={s.control}><h2>Trạng thái nền tảng</h2><div className={s.runtimeState}><span className={data.runtime?.assistance_enabled?s.dot:s.pausedDot}/><strong>{data.runtime?.assistance_enabled?'AI đang được phép chạy':'AI đang tạm dừng'}</strong></div><p>{data.runtime?.daily_call_limit} lượt gọi/ngày · cấu hình v{data.runtime?.version}</p><p>Models được duyệt: <strong>{data.policy?.approved_models?.join(', ')||'Chưa có'}</strong></p><details><summary>Thay đổi trạng thái AI</summary><form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);mutate('/platform/ai-pause','PATCH',{version:data.runtime.version,enabled:f.get('enabled')==='true',reason:f.get('reason')});}}><label>Trạng thái mới<select name="enabled" defaultValue={String(!data.runtime?.assistance_enabled)}><option value="false">Tạm dừng</option><option value="true">Cho phép theo chính sách</option></select></label><label>Lý do<textarea name="reason" required maxLength="500"/></label><button disabled={busy}>Lưu trạng thái AI</button></form></details><p className={s.muted}>Mở lại AI giữ nguyên các giới hạn và mô hình đã duyệt.</p></section><section className={s.control}><h2>Phạm vi kiểm tra</h2><p>Chọn đại lý để xem traces, receipts và cấu hình logs. Dữ liệu hội thoại riêng được che trước khi lưu.</p><ResourceState resource={roster}/>{roster.data&&<label>Đại lý<select value={selected||''} onChange={e=>setTenant(e.target.value)}>{roster.data.items.map(t=><option key={t.id} value={t.id}>{t.name} · {t.environment}</option>)}</select></label>}{!roster.loading&&!selected&&<p>Chưa có đại lý để kiểm tra.</p>}<Link href="/platform">Quản lý đại lý & subscriptions</Link><p className={s.muted}>Danh sách đang hiển thị tối đa 50 đại lý.</p><div className={s.sectionHeading}><button disabled={roster.loading||pages.length===1} onClick={()=>{setPages(p=>p.slice(0,-1));setTenant('');}}>Đại lý trang trước</button><button disabled={roster.loading||roster.data?.items.length!==50} onClick={()=>{setPages(p=>[...p,roster.data.items.at(-1).id]);setTenant('');}}>Đại lý trang sau</button></div></section></div>
    <PlatformAiPolicyForm key={data.policy?.version||0} policy={data.policy} busy={busy} mutate={mutate}/>
    {selected&&<AiTraceExplorer key={selected} platform tenantId={selected}/>}
    <details className={s.auditGuide}><summary>Phạm vi AI đã kiểm tra</summary><div className={s.auditRows}>{[['Khách hàng','Hội thoại / tìm kiếm thủ công; không gọi AI trực tiếp khi bật tenant.'],['Sale','OFF / MANUAL / LIVE; phân tích dùng durable job và credits chung.'],['Tích hợp API','Analysis có idempotency, quyền, hạn mức và receipts; tìm kiếm thương mại dùng bộ lọc không gọi embeddings.'],['Worker & indexing','Job có lease và quyền hạn; trace context truyền đến Sale AI; embeddings qua provider gate.'],['Legacy & demo','API legacy từ chối thiếu tenant authority khi bật tenant; demo Sale AI bị vô hiệu hóa.'],['Chatbot','Người phụ trách khác triển khai; không nằm trong audit thực thi này.']].map(([title,text])=><div key={title}><h3>{title}</h3><p>{text}</p></div>)}</div></details>
  </>;
}
