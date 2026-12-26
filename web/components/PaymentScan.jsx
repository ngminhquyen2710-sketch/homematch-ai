"use client";
import { useCallback, useEffect, useRef, useState } from 'react';
import PaymentCountdown from './PaymentCountdown';
import { requestJson } from '../lib/request';
import './payment-demo.css';

export default function PaymentScan(){
  const token=useRef(''),lock=useRef(false);
  const [payment,setPayment]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[expired,setExpired]=useState(false);
  const expire=useCallback(()=>setExpired(true),[]);
  async function fetchPayment(confirm=false){
    if(lock.current)return;
    lock.current=true;setBusy(true);setError('');
    try{setPayment(await requestJson('/api/payment-demo/qr/'+(confirm?'confirm':'status'),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-HomeMatch':'1'},body:JSON.stringify({token:token.current})}));}
    catch(e){setError(e.message);}
    finally{lock.current=false;setBusy(false);}
  }
  useEffect(()=>{token.current=new URLSearchParams(window.location.hash.slice(1)).get('token')||'';if(token.current)fetchPayment();else setError('Mã thanh toán không hợp lệ.');},[]);
  return <main className="payment-scan payment-demo"><section className="workspace-card"><p className="hm-kicker">HOMEMATCH · THANH TOÁN</p><h1>{payment?.status==='PAID'?'Thanh toán thành công':'Xác nhận thanh toán'}</h1>{error && <p role="alert" className="payment-error">{error}</p>}{!payment&&!error&&<p role="status">Đang tải giao dịch…</p>}{payment&&<><p className="payment-price">{new Intl.NumberFormat('vi-VN',{style:'currency',currency:'VND'}).format(payment.amount_vnd)}</p><dl className="payment-details"><div><dt>Người nhận</dt><dd>{payment.recipient}</dd></div><div><dt>Gói dịch vụ</dt><dd>{payment.plan}</dd></div><div><dt>Nội dung thanh toán</dt><dd>{payment.reference}</dd></div></dl>{payment.status==='PAID'?<p role="status">Đã ghi nhận thanh toán. Bạn có thể quay lại màn hình đặt hàng.</p>:payment.status==='PENDING'?<><PaymentCountdown expiresAt={payment.expires_at} serverTime={payment.server_time} onExpire={expire}/><button disabled={busy||expired} onClick={()=>fetchPayment(true)}>Xác nhận thanh toán</button><p>Kiểm tra số tiền và người nhận trước khi xác nhận.</p></>:<p role="status">Mã thanh toán đã hết hiệu lực. Quay lại đơn hàng để mở mã mới.</p>}</>}{busy&&<p role="status">Đang xử lý…</p>}</section></main>;
}
