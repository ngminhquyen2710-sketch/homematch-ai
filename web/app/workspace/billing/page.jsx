"use client";
import { useState } from 'react';
import Link from 'next/link';
import { api } from '../../../lib/api';
import { amountLabel, dateLabel, ResourceState, useMutation, useResource } from '../../../components/Workspace';
import SubscriptionPlans from '../../../components/SubscriptionPlans';

export default function Page() {
  const resource=useResource('/workspace/billing'); const mutation=useMutation(resource.reload);
  const [password,setPassword]=useState(''); const [pack,setPack]=useState('');
  const [requestKey,setRequestKey]=useState(null);
  const [selectedPlan,setSelectedPlan]=useState('pilot-v1-2026-10-04');
  function order(kind,version_id){ const key=requestKey?.kind===kind && requestKey?.version_id===version_id ? requestKey.key : crypto.randomUUID();setRequestKey({kind,version_id,key});return mutation.run(async()=>{const result=await api('/workspace/billing/orders','POST',{kind,version_id,request_key:key});setRequestKey(null);return result;}); }
  const data=resource.data;
  const ready=data?.readiness && ['terms_and_data_rights','inventory_mapping','safe_policy','sandbox_contract','human_review'].every(k=>data.readiness[k]) && data.readiness.integration_owner;
  return <section className="workspace-card"><h2>Đơn hàng và kỳ dịch vụ</h2><ResourceState resource={resource}/>
    <p><Link href="/demo/payment?scope=workspace">Thanh toán qua VNPay</Link></p>
    {data && <><p>Phương thức: {data.payment_mode==='manual_bank'?'Chuyển khoản ngân hàng, xác minh độc lập':data.payment_mode}.</p>
      <p>Thanh toán chuyển khoản theo thông tin tài khoản được cung cấp trong báo giá và hợp đồng dịch vụ.</p>
      <p>Trạng thái: {data.subscription?.state || 'Chưa có đơn hàng'}. Hạn kích hoạt: {dateLabel(data.subscription?.activation_deadline)}.</p>
      <p>Sau khi hoàn tất thanh toán ban đầu, Owner kiểm tra cấu hình và kích hoạt chu kỳ dịch vụ 30 ngày cùng hạn mức tương ứng của gói cước.</p>
      <fieldset className="subscription-plan-picker"><legend>Gói cho kỳ dịch vụ kế tiếp</legend><SubscriptionPlans plans={data.plans} selectedId={selectedPlan} disabled={mutation.busy} onSelect={setSelectedPlan}/></fieldset>
      <p>Giá và quyền lợi được lưu theo gói tại thời điểm tạo đơn. Thay đổi gói có hiệu lực ở kỳ kế tiếp; thuế và chứng từ theo báo giá đã ký.</p>
      <button disabled={mutation.busy || !data.plans.some(p=>p.id===selectedPlan)} onClick={()=>order('BASE_TERM',selectedPlan)}>Tạo đơn gói {data.plans.find(p=>p.id===selectedPlan)?.name || selectedPlan}</button>
      {data.packs.length ? <form className="workspace-form" onSubmit={e=>{e.preventDefault();order('TOP_UP',pack);}}><label>Top-up đã công bố<select required value={pack} onChange={e=>setPack(e.target.value)}><option value="">Chọn gói</option>{data.packs.map(p=><option key={p.id} value={p.id}>{p.actions} action · {amountLabel(p.price_vnd)} VND</option>)}</select></label><p>Áp dụng cho chu kỳ đang hoạt động; gói bổ sung hết hạn độc lập sau 90 ngày và không gia hạn chu kỳ chính.</p><button disabled={mutation.busy}>Tạo đơn top-up</button></form> : null}
      <h3>Điều kiện sẵn sàng</h3>{data.readiness ? <><p>Người phụ trách tích hợp: {data.readiness.integration_owner}. Xác minh lúc {dateLabel(data.readiness.verified_at)}.</p><ul>{[['terms_and_data_rights','Điều khoản và quyền dữ liệu'],['inventory_mapping','Ánh xạ kho'],['safe_policy','Chính sách an toàn'],['sandbox_contract','Thử hợp đồng sandbox'],['human_review','Quy trình duyệt của con người']].map(([key,label])=><li key={key}>{data.readiness[key]?'Đã xác minh':'Chưa xác minh'} · {label}</li>)}</ul></> : <p>Chưa có bằng chứng sẵn sàng do vận hành xác minh.</p>}
      <h3>Đơn hàng</h3>{data.invoices.length ? <ul className="workspace-list">{data.invoices.map(invoice=><li key={invoice.id}><h4>{data.plans.find(p=>p.id===invoice.plan_id)?.name || invoice.purpose} · {invoice.id}</h4><p>{amountLabel(invoice.amount_vnd)} VND · {invoice.status} · {invoice.fulfillment} · {invoice.channel}</p>
        <p>Hạn đơn {dateLabel(invoice.expires_at)} · thời điểm bắt đầu đã lên lịch {dateLabel(invoice.scheduled_start)}</p>
        {invoice.fulfillment==='AWAITING_ACTIVATION' && data.billing_role==='OWNER' && <form className="workspace-form" onSubmit={e=>{e.preventDefault();mutation.run(async()=>{try{return await api('/workspace/billing/activate','POST',{invoice_id:invoice.id,password});}finally{setPassword('');}});}}>
          <label>Mật khẩu Owner hiện tại<input type="password" required autoComplete="current-password" maxLength={200} value={password} onChange={e=>setPassword(e.target.value)}/></label>
          <p>Hệ thống sẽ kích hoạt chu kỳ mới và cấp số dư tương ứng sau khi xác thực quyền Owner và trạng thái đơn hàng.</p><button disabled={mutation.busy || !ready}>Xác nhận kích hoạt kỳ 30 ngày</button>
        </form>}</li>)}</ul> : <p>Chưa có đơn hàng.</p>}
      <h3>Biên nhận xác minh độc lập</h3>{data.receipts.length ? <ul>{data.receipts.map(row=><li key={row.id}>{amountLabel(row.amount_vnd)} VND · đơn {row.invoice_id} · {dateLabel(row.verified_at)} · bằng chứng {row.evidence_reference}</li>)}</ul> : <p>Chưa có biên nhận thanh toán.</p>}
      <h3>Các kỳ đã ghi nhận</h3>{data.terms.length ? <ul>{data.terms.map(row=><li key={row.id}>{dateLabel(row.starts_at)} → {dateLabel(row.ends_at)} · đọc/xuất đến {dateLabel(row.read_until)}</li>)}</ul> : <p>Chưa có kỳ dịch vụ.</p>}
      <p>Khi hủy gia hạn, dịch vụ vẫn duy trì đến hết kỳ hiện tại. Trường hợp thanh toán gia hạn sớm, số dư mới sẽ bắt đầu tính từ ngày đầu của kỳ tiếp theo.</p>
      <button disabled={mutation.busy} onClick={()=>mutation.run(()=>api('/workspace/billing/cancel-renewal','POST'))}>Hủy gia hạn kế tiếp</button>
      {mutation.notice}<div className="workspace-actions"><button onClick={resource.reload}>Tải lại trạng thái</button></div>
    </>}
  </section>;
}
