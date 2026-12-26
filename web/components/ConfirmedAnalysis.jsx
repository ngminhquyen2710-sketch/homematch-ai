"use client";
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '../lib/api';
import { amountLabel } from './Workspace';
import { useStaff } from './StaffShell';

// Keep request identities across conversation-panel remounts in this document only.
// No conversation text, credentials or durable browser storage is retained.
const pendingAnalyses = new Map();

export default function ConfirmedAnalysis({ conversationId }) {
  const { user } = useStaff();
  const scope = `${user?.id}:${user?.membership_id || 'legacy'}:${conversationId}`;
  const [preview,setPreview]=useState(null); const [confirmed,setConfirmed]=useState(false);
  const [operation,setOperation]=useState(null); const [error,setError]=useState(''); const [busy,setBusy]=useState(false);
  const requestKey=useRef(null); const lock=useRef(false);
  const [uncertain,setUncertain]=useState(false);
  const activeConversation=useRef(conversationId); activeConversation.current=conversationId;
  useEffect(()=>{const pending=pendingAnalyses.get(scope);setPreview(pending?.preview || null);setConfirmed(false);setOperation(pending?.operation || null);setError(pending ? 'Yêu cầu trước vẫn cần kiểm tra. Tải lại trạng thái hoặc thử lại cùng yêu cầu trước khi chuẩn bị phiên bản mới.' : '');setBusy(false);setUncertain(!!pending && !pending.operation);lock.current=false;requestKey.current=pending?.key || null;},[scope]);
  useEffect(()=>{if(operation)pendingAnalyses.set(scope,{key:requestKey.current,operation:{id:operation.id,state:operation.state,job:operation.job ? {state:operation.job.state} : null}});},[scope,operation]);
  useEffect(()=>{
    if(!operation || !['RESERVED','UNKNOWN'].includes(operation.state)) return;
    let stopped=false; let timer;
    const poll=async()=>{try{const result=await api(`/sale-ai/analyses/${operation.id}`);if(stopped)return;setOperation(result);
      if(['QUEUED','RUNNING'].includes(result.job?.state))timer=setTimeout(poll,2000);
    }catch(e){if(!stopped)setError(`Tải trạng thái bị gián đoạn: ${e.message}. Kiểm tra lại trước khi gửi yêu cầu mới.`);}};
    timer=setTimeout(poll,1500);return()=>{stopped=true;clearTimeout(timer);};
  },[operation?.id,conversationId]);
  async function prepare(){if(lock.current||uncertain)return;lock.current=true;setBusy(true);setError('');setConfirmed(false);const selected=conversationId;
    try{const result=await api(`/sale-ai/analysis-preview/${encodeURIComponent(selected)}`);if(activeConversation.current!==selected)return;setPreview(result);requestKey.current=crypto.randomUUID();}
    catch(e){if(activeConversation.current===selected)setError(e.message);}finally{if(activeConversation.current===selected){lock.current=false;setBusy(false);}}}
  async function submit(event){event.preventDefault();if(lock.current||!confirmed||!preview)return;lock.current=true;setUncertain(true);setBusy(true);setError('');const selected=conversationId;
    pendingAnalyses.set(scope,{key:requestKey.current,preview});
    try{const value=await api('/sale-ai/analyses','POST',{conversation_id:selected,input_revision:preview.input_revision,inventory_version:preview.inventory_version,policy_version:preview.policy_version,confirmed:true,rerun_consent:{inventory_version:preview.inventory_version,policy_version:preview.policy_version,action_cost:1,confirmed:true}},undefined,undefined,{headers:{'Idempotency-Key':requestKey.current}});
      if(typeof value?.id !== 'string' || !value.id || !['RESERVED','UNKNOWN','COMMITTED','RELEASED'].includes(value.state))throw new Error('Chưa nhận được mã và trạng thái thao tác hợp lệ');
      pendingAnalyses.set(scope,{key:requestKey.current,operation:{id:value.id,state:value.state,job:value.job ? {state:value.job.state} : null}});
      if(activeConversation.current!==selected)return;setOperation(value);setConfirmed(false);setUncertain(false);
    }catch(e){if(e.status && e.status<500)pendingAnalyses.delete(scope);if(activeConversation.current===selected){if(e.status && e.status<500)setUncertain(false);setError(`${e.message}. Nếu mất kết nối, thử lại cùng yêu cầu; không chuẩn bị yêu cầu mới trước khi kiểm tra trạng thái.`);}}
    finally{if(activeConversation.current===selected){lock.current=false;setBusy(false);}}}
  return <section className="confirmed-analysis"><h2>Phân tích AI có xác nhận</h2>
    <p>Phân tích AI hợp lệ dùng 1 action. Bạn duyệt bản nháp trước khi gửi khách.</p>
    <div className="analysis-actions"><button className="staff-btn staff-btn-primary" type="button" disabled={busy || uncertain || operation?.state==='RESERVED' || operation?.state==='UNKNOWN'} onClick={prepare}>Kiểm tra số dư và phiên bản</button><div className="analysis-links"><Link href="/homes">Tìm theo bộ lọc thủ công</Link><Link href="/staff/usage">Xem số dư cá nhân</Link></div></div>
    <details className="analysis-cost-note"><summary>Cách tính action</summary><p>Hội thoại không tự gọi phân tích trả phí. Kết quả thủ công hoặc thất bại không trừ action. Kết quả chưa rõ giữ số dư đến khi xử lý.</p></details>
    {preview && !operation && <form onSubmit={submit} className="workspace-form"><p>Số dư chung: {amountLabel(preview.usage.shared?.available)}. Nguồn tính phí: {preview.usage.compute_payer || 'Chưa được phép'}.</p>
      <p>Hội thoại phiên bản {preview.input_revision} · kho {preview.inventory_version} · chính sách {preview.policy_version ?? 'Chưa có'}.</p>
      {preview.usage.blocking_reason && <p role="status">{preview.usage.blocking_reason}</p>}
      <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>Tôi xác nhận phân tích phiên bản này và dùng tối đa 1 action nếu kết quả AI hợp lệ; tôi sẽ duyệt trước khi gửi khách.</label>
      <button className="staff-btn staff-btn-primary" disabled={busy||!confirmed||!!preview.usage.blocking_reason||!preview.input_revision}>Gửi phân tích đã xác nhận</button>
    </form>}
    {operation && <><p role="status">Thao tác {operation.id} · {operation.state} · {operation.job?.state || 'Đang xếp hàng'}.</p>
      <p>{operation.state==='COMMITTED'?'Đã trừ 1 action.':operation.state==='RELEASED'?'Không trừ action.':'Đang giữ số dư; không gửi lại thành một yêu cầu mới.'}</p>
      <button type="button" onClick={async()=>{try{setOperation(await api(`/sale-ai/analyses/${operation.id}`));setError('');}catch(e){setError(e.message);}}}>Tải lại trạng thái</button>
      {operation.result && <><h4>Bản nháp cần duyệt</h4><p>{operation.result.draft || 'Kết quả thủ công; không có bản nháp AI hợp lệ.'}</p>
        <p>{operation.result.search?.no_match?'Chưa có căn đạt đủ điều kiện bắt buộc.':'Các căn có bằng chứng phù hợp:'}</p>
        <ul>{operation.result.search?.candidates?.map(row=><li key={row.external_id}>{row.external_id} · {row.facts.title} · phiên bản {row.property_version}</li>)}</ul>
        <details><summary>Tiêu chí và bằng chứng</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(operation.result.search,null,2)}</pre></details></>}
      {['COMMITTED','RELEASED'].includes(operation.state) && <button type="button" onClick={()=>{pendingAnalyses.delete(scope);setOperation(null);setPreview(null);setConfirmed(false);}}>Chuẩn bị một phiên bản khác</button>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
