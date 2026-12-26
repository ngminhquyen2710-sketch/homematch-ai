"use client";
import { useEffect, useState } from 'react';

export default function PaymentCountdown({expiresAt, serverTime, onExpire}) {
  const [remaining,setRemaining] = useState(null);
  useEffect(()=>{
    const offset = serverTime ? serverTime * 1000 - Date.now() : 0;
    let notified=false;
    function tick(){
      const seconds=Math.max(0,Math.ceil((expiresAt*1000-Date.now()-offset)/1000));
      setRemaining(seconds);
      if(!seconds && !notified){notified=true;onExpire?.();}
    }
    tick();const interval=setInterval(tick,1000);
    return()=>clearInterval(interval);
  },[expiresAt,serverTime,onExpire]);
  return <p className={`payment-countdown ${remaining===0?'payment-countdown-expired':''}`} role="timer" aria-label="Thời gian thanh toán còn lại">{remaining===null?'Đang kiểm tra thời hạn…':remaining===0?'Mã thanh toán đã hết hạn':<>Mã hết hạn sau <strong>{String(Math.floor(remaining/60)).padStart(2,'0')}:{String(remaining%60).padStart(2,'0')}</strong></>}</p>;
}
