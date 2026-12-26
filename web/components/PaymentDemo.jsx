"use client";
import { useCallback, useEffect, useRef, useState } from 'react';
import PaymentCountdown from './PaymentCountdown';
import './payment-demo.css';
import SubscriptionPlans from './SubscriptionPlans';
import { requestJson } from '../lib/request';

const money = n => new Intl.NumberFormat('vi-VN', {style:'currency',currency:'VND'}).format(n);
const date = n => n ? new Date(n * 1000).toLocaleString('vi-VN') : '—';
const labels = { PENDING:'Chờ thanh toán', PAID:'Thanh toán thành công', FAILED:'Thanh toán thất bại', CANCELLED:'Đã hủy', EXPIRED:'Giao dịch hết hạn', SUPERSEDED:'Đã thay thế bằng đơn hiện tại' };

export default function PaymentDemo() {
  const [data,setData] = useState(null), [order,setOrder] = useState(null), [gateway,setGateway] = useState(false);
  const [busy,setBusy] = useState(false), [error,setError] = useState('');
  const [qrExpired,setQrExpired] = useState(false);
  const [selectedId,setSelectedId] = useState('pilot-v1-2026-10-04');
  const [username,setUsername] = useState(''), [password,setPassword] = useState('');
  const [agencyName,setAgencyName] = useState(''), [agencySlug,setAgencySlug] = useState('');
  const orderKey = useRef(null), checkoutKey = useRef(null), lock = useRef(false);
  const title = useRef(null);
  const apiBase = useRef('/api/payment-demo');
  async function request(path='', body) {
    return requestJson(apiBase.current + path, {method:body === undefined ? 'GET':'POST', credentials:'same-origin', cache:'no-store', headers:{'Content-Type':'application/json','X-HomeMatch':'1'}, ...(body === undefined ? {} : {body:JSON.stringify(body)})});
  }
  useEffect(()=>{let active=true;(async()=>{
    const query = new URLSearchParams(window.location.search);
    try {
      const profile = await requestJson('/api/hm/auth/me', {credentials:'same-origin',cache:'no-store',headers:{'X-HomeMatch':'1'}});
      if(profile.tenant_mode && profile.membership_id) apiBase.current='/api/hm/workspace/billing/payment-experience';
      else if(query.get('scope')==='workspace') throw new Error('Chọn workspace trước khi thanh toán.');
    } catch(e) {if(e.status!==401 || query.get('scope')==='workspace') throw e;}
    const d=await request();
    const unfinished=d.orders.find(row=>['PENDING','FAILED','CANCELLED','EXPIRED'].includes(row.status));
    const resumed=unfinished ? await request(`/orders/${unfinished.id}`) : null;
    if(active){setData(d);if(resumed){setOrder(resumed);setSelectedId(resumed.plan_id);}else if(d.plans.some(p=>p.id===query.get('plan')))setSelectedId(query.get('plan'));}
  })().catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[]);
  useEffect(()=>{if(order)title.current?.focus({preventScroll:true});},[order?.id,gateway,order?.status,order?.account?.id]);
  useEffect(()=>{setUsername(order?.account_setup?.username || '');setPassword('');setAgencyName(order?.account_setup?.agency_name || '');setAgencySlug(order?.account_setup?.agency_slug || '');},[order?.id]);
  const attempt=order?.attempts.at(-1);
  useEffect(()=>{setQrExpired(false);},[attempt?.id]);
  useEffect(()=>{
    if(!gateway || !order || order.status!=='PENDING')return;
    let active=true,inFlight=false;
    async function poll(){
      if(inFlight||lock.current)return;
      inFlight=true;
      try{const row=await request(`/orders/${order.id}`);if(active){setOrder(row);if(row.status!=='PENDING'){setGateway(false);setData(await request());}}}
      catch(e){if(active)setError(e.message);}
      finally{inFlight=false;}
    }
    const interval=setInterval(poll,5000);
    const visible=()=>{if(document.visibilityState==='visible')poll();};
    document.addEventListener('visibilitychange',visible);
    return()=>{active=false;clearInterval(interval);document.removeEventListener('visibilitychange',visible);};
  },[gateway,order?.id,order?.status]);
  const expireQr=useCallback(()=>{setQrExpired(true);},[]);
  async function run(action) {
    if(lock.current)return;
    lock.current=true;setBusy(true);setError('');
    try {await action();setData(await request());} catch(e){setError(e.message);}
    finally {lock.current=false;setBusy(false);}
  }
  function create(){run(async()=>{orderKey.current ||= crypto.randomUUID();const row=await request('/orders',{request_key:orderKey.current,plan_id:selectedId});setOrder(row);setGateway(false);orderKey.current=null;checkoutKey.current=null;});}
  function checkout(){run(async()=>{checkoutKey.current ||= crypto.randomUUID();const row=await request(`/orders/${order.id}/checkout`,{request_key:checkoutKey.current});setOrder(row);setGateway(row.status !== 'PAID');checkoutKey.current=null;});}
  function finish(outcome){run(async()=>{const row=await request(`/orders/${order.id}/result`,{attempt_id:order.attempts.at(-1).id,outcome});setOrder(row);setGateway(false);});}
  function saveAccountSetup(event){event.preventDefault();run(async()=>{setOrder(await request(`/orders/${order.id}/account`,{username,password,...(data.agency_setup_required ? {agency_name:agencyName.trim(),agency_slug:agencySlug} : {})}));setPassword('');});}
  const steps = data?.workspace ? ['Chọn gói','Đơn hàng','Thanh toán','Kết quả','Kích hoạt'] : ['Chọn gói','Đơn hàng','Tài khoản Admin','Thanh toán','Kết quả','Kích hoạt'];
  const step = !order ? 1 : gateway ? steps.length-2 : order.status === 'PAID' ? order.activation ? steps.length : steps.length-1 : data?.account_setup_available ? 3 : 2;
  const setupForm = <form className="payment-account" onSubmit={saveAccountSetup}><h3>Thiết lập tài khoản Admin</h3><p>{order?.status === "PAID" ? "Thanh toán đã thành công. Chọn tên đăng nhập khác để hoàn tất tạo tài khoản." : "Chọn tên đăng nhập và mật khẩu trước khi thanh toán. Tài khoản chỉ được tạo khi thanh toán thành công."}</p>{data?.agency_setup_required && <><label htmlFor="payment-agency-name">Tên đại lý</label><input id="payment-agency-name" required maxLength={200} value={agencyName} disabled={busy} onChange={e=>setAgencyName(e.target.value)}/><label htmlFor="payment-agency-slug">Đường dẫn đại lý</label><input id="payment-agency-slug" required minLength={3} maxLength={64} pattern={'[a-z0-9][a-z0-9\\-]{2,63}'} value={agencySlug} disabled={busy} onChange={e=>setAgencySlug(e.target.value.toLowerCase())}/><p>/agencies/{agencySlug || 'newone'} · Chữ thường, số và dấu gạch ngang.</p></>}<label htmlFor="payment-username">Tên đăng nhập</label><input id="payment-username" name="username" autoComplete="username" required minLength={3} maxLength={100} pattern="[A-Za-z0-9][A-Za-z0-9_.@\-]{2,99}" value={username} disabled={busy} onChange={e=>setUsername(e.target.value)}/><label htmlFor="payment-password">Mật khẩu</label><input id="payment-password" name="password" type="password" autoComplete="new-password" required minLength={12} maxLength={200} aria-describedby="payment-password-hint" value={password} disabled={busy} onChange={e=>setPassword(e.target.value)}/><p id="payment-password-hint">Dùng ít nhất 12 ký tự.</p><button disabled={busy} type="submit">Lưu tài khoản và tiếp tục</button></form>;
  const selectedPlan = data?.plans.find(p=>p.id===selectedId);
  return <div className="payment-demo">
    <ol className="payment-steps" aria-label="Tiến trình thanh toán">{steps.map((text,i)=><li key={text} aria-current={step===i+1?'step':undefined}><span>{i+1}</span>{text}</li>)}</ol>
    {error && <p role="alert" className="payment-error">{error} <button disabled={busy} onClick={()=>!data ? window.location.reload() : run(async()=>setData(await request()))}>Tải lại</button></p>}
    {data?.workspace && <p>Thanh toán cho workspace <strong>{data.workspace.name}</strong>. Tài khoản và workspace hiện tại được giữ nguyên.</p>}
    {!data && !error && <p role="status">Đang tải thông tin thanh toán…</p>}
    {data && !order && <fieldset className="subscription-plan-picker"><legend>Chọn gói dịch vụ</legend><SubscriptionPlans plans={data.plans} selectedId={selectedId} disabled={busy} onSelect={id=>{setSelectedId(id);orderKey.current=null;}}/></fieldset>}
    {data && <div className="payment-layout"><section className="workspace-card">
      <p className="hm-kicker">{gateway?'THANH TOÁN QUA VNPay':`HOMEMATCH · ${order?.name || selectedPlan?.name || ''}`}</p>
      <h2 tabIndex={-1} ref={title}>{gateway?'VNPay · Xác nhận giao dịch':order?labels[order.status]:'Gói dịch vụ dành cho đại lý'}</h2>
      {!order ? <><p className="payment-price">{money(selectedPlan?.first_price_vnd)}</p><p>Gói {selectedPlan?.name} · {selectedPlan?.term_days} ngày dịch vụ · {selectedPlan?.actions.toLocaleString('vi-VN')} lượt phân tích.</p><p>Tạo đơn hàng, lưu thông tin tài khoản và quét mã QR để thanh toán.</p><button disabled={busy || !selectedPlan} onClick={create}>Tạo đơn và tiếp tục</button></> : <>
        <dl className="payment-details"><div><dt>Gói dịch vụ</dt><dd>{order.name}</dd></div><div><dt>Mã đơn</dt><dd>{order.id}</dd></div><div><dt>Số tiền</dt><dd>{money(order.amount_vnd)}</dd></div><div><dt>Trạng thái</dt><dd>{labels[order.status]}</dd></div></dl>
        {!gateway && order.status !== "PAID" && order.status !== "SUPERSEDED" && data.account_setup_available && (!order.account_setup ? setupForm : <p>Đã lưu thông tin cho Admin <strong>{order.account_setup.username}</strong>. Tài khoản sẽ được tạo sau khi thanh toán thành công.</p>)}
        {gateway ? <><div className="payment-qr"><h3>Quét mã QR để thanh toán</h3>{attempt?.qr && !qrExpired && order.status==='PENDING' ? <><img src={attempt.qr.image} alt="Mã QR thanh toán" width={280} height={280}/><p>Dùng camera điện thoại để quét mã và kiểm tra giao dịch.</p><a href={attempt.qr.url} target="_blank" rel="noopener noreferrer">Mở trang thanh toán</a><dl className="payment-details"><div><dt>Người nhận</dt><dd>{attempt.qr.recipient}</dd></div><div><dt>Nội dung thanh toán</dt><dd>{attempt.qr.reference}</dd></div><div><dt>Số tiền thanh toán</dt><dd>{money(attempt.qr.amount_vnd)}</dd></div></dl></> : <p role="status">{qrExpired?'Mã thanh toán đã hết hạn. Kiểm tra trạng thái để mở mã mới.':'Đang tải mã thanh toán…'}</p>}<PaymentCountdown expiresAt={attempt?.expires_at} serverTime={order.server_time} onExpire={expireQr}/><p>Hiệu lực đến {date(attempt?.expires_at)}.</p><p>Đơn hàng tự cập nhật khi nhận được thanh toán.</p></div><button disabled={busy || qrExpired} onClick={()=>finish('CANCELLED')}>Hủy thanh toán</button></> : order.status !== 'PAID' ? <><p>{order.status==='PENDING'?'Đơn hàng đã được lưu. Nhấn tiếp tục để mở cổng thanh toán.':'Chưa ghi nhận khoản thanh toán. Bạn có thể thử lại trên cùng đơn hàng.'}</p><button disabled={busy || order.status==='SUPERSEDED' || (data.account_setup_available && !order.account_setup)} onClick={checkout}>{order.status==='PENDING'?'Thanh toán qua VNPay':'Thử thanh toán lại'}</button></> : <>
          <p role="status">Đã nhận kết quả và ghi biên nhận {order.receipt.id.replace(/^DEMO-/, 'HM-')} lúc {date(order.receipt.paid_at)}.</p>
          {data.workspace ? <p><a href="/workspace/billing">Quay lại Thanh toán trong workspace</a></p> : order.account ? <div className="payment-success"><h3>Tài khoản Admin đã được tạo</h3><p>Tên đăng nhập: <strong>{order.account.username}</strong></p><a href="/staff/login">Đăng nhập trang quản trị</a></div> : <p role={order.account_setup_error ? "alert" : "status"}>{order.account_setup_error || (order.account_setup ? "Đang hoàn tất tài khoản Admin. Nhấn Kiểm tra trạng thái để thử lại." : "Đơn này chưa có thông tin tài khoản Admin.")}</p>}
          {!order.account && (order.account_setup_error?.startsWith("Tên đăng nhập") || order.account_setup_error?.startsWith("Đường dẫn")) && setupForm}
          {order.account?.agency_url && <p>Đại lý <strong>{order.account.workspace_name}</strong>: <a href={order.account.agency_url}>{order.account.agency_url}</a></p>}
          {order.activation ? <div className="payment-success"><h3>Dịch vụ đã kích hoạt</h3><p>{date(order.activation.starts_at)} → {date(order.activation.ends_at)}</p><p>Số dư: {order.activation.actions.toLocaleString('vi-VN')} lượt phân tích.</p></div> : <><p>Giao dịch thanh toán đã hoàn tất. Nhấn kích hoạt để bắt đầu chu kỳ dịch vụ.</p><button disabled={busy} onClick={()=>run(async()=>setOrder(await request(`/orders/${order.id}/activate`,{})))}>Kích hoạt dịch vụ</button></>}
        </>}
        {!!order.attempts.length && <><h3>Lịch sử xử lý giao dịch</h3><ul className="payment-history">{order.attempts.map(a=><li key={a.id}><strong>{labels[a.status]}</strong> · {date(a.completed_at || a.created_at)}<small>{a.id}{a.response_code && ` · Mã kết quả ${a.response_code}`}</small></li>)}</ul></>}
        <div className="workspace-actions"><button disabled={busy} onClick={()=>run(async()=>setOrder(await request(`/orders/${order.id}`)))}>Kiểm tra trạng thái</button><button disabled={busy} onClick={()=>{setOrder(null);setGateway(false);}}>Về danh sách đơn</button></div>
      </>}
      {busy && <p role="status">Đang xử lý và lưu giao dịch…</p>}
    </section><aside className="workspace-card"><h2>Đơn hàng của bạn</h2><p>Có thể tải lại trang và mở đơn để xem trạng thái đã lưu.</p>{data.orders.length ? <ul className="payment-history">{data.orders.map(row=><li key={row.id}><strong>{row.name} · {money(row.amount_vnd)}</strong><p>{labels[row.status]}{row.activation?' · Đã kích hoạt':''}</p><small>{row.id}</small><button disabled={busy} onClick={()=>run(async()=>{setOrder(await request(`/orders/${row.id}`));setGateway(false);})}>Xem đơn hàng</button></li>)}</ul> : <p>Chưa có đơn. Tạo đơn đầu tiên để bắt đầu.</p>}</aside></div>}
  </div>;
}
