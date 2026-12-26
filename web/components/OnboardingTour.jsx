"use client";
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '../lib/api';

export const tours={
  admin:[
    {title:'Kiểm tra Owner và điều kiện sẵn sàng',text:'Đọc checklist do máy chủ cung cấp. Tour không xác minh thanh toán hoặc quyền dữ liệu.',href:'/onboarding',target:'setup-checklist'},
    {title:'Chính sách an toàn',text:'Chọn preset đã duyệt và giới hạn đầu vào. Người phụ trách duyệt mọi kết quả gửi khách.',href:'/workspace/ai'},
    {title:'Đội ngũ quản lý',text:'Mời thành viên là tùy chọn; phân quyền theo trách nhiệm. Người dùng cuối vẫn thuộc hệ thống của đại lý.',href:'/workspace/team'},
    {title:'Kích hoạt riêng sau xác minh',text:'Owner kiểm tra tiền và bằng chứng sẵn sàng ở trang thanh toán. Kích hoạt bắt đầu kỳ và số dư cùng lúc.',href:'/workspace/billing'},
  ],
  developer:[
    {title:'Backend và khóa tối thiểu',text:'Tạo khóa sandbox có scope, ngày hết hạn và giới hạn. Giữ bí mật ở máy chủ; không đưa vào trình duyệt.',href:'/workspace/keys'},
    {title:'Dữ liệu có nguồn và quyền',text:'Gửi tin cấu trúc hoặc dry-run import có provenance. Xử lý lỗi, đọc lại inventory version và review trước commit.',href:'/developers'},
    {title:'Ý định phân tích và polling',text:'Search cấu trúc không trừ action. Chỉ POST analyses sau xác nhận, giữ Idempotency-Key và operation ID để poll qua restart.',href:'/developers'},
    {title:'Lỗi, duyệt và thử sandbox',text:'Tôn trọng 409/429 và UNKNOWN. Duyệt draft/bằng chứng trong frontend của đại lý. Bài tập tổng hợp dùng ngân sách nền tảng hữu hạn, không cấp action trả phí.',href:'/developers'},
  ],
  sales:[
    {title:'Đọc số dư cá nhân và dùng chung',text:'Pending/UNKNOWN giữ số dư. Giới hạn cá nhân đặt lại theo kỳ; trống nghĩa là trong pool chung.',href:'/staff/usage'},
    {title:'Làm việc thủ công',text:'Lọc theo dữ liệu cấu trúc và nhập tiêu chí thủ công. Chưa cần gọi AI hoặc bắt đầu kỳ trả phí để học luồng mô phỏng đã được cấp.',href:'/homes'},
    {title:'Phân tích có xác nhận',text:'Sau kích hoạt, xem phiên bản và số dư trước khi yêu cầu phân tích thật từ hội thoại được giao.',href:'/staff/chat'},
    {title:'Duyệt trước khi chia sẻ',text:'Kiểm tra dữ kiện, sửa bản nháp và dùng quy trình duyệt của người phụ trách. Tour không tự gửi kết quả cho khách.',href:'/staff/chat'},
  ],
};

export default function OnboardingTour({ name, saved, version, reload }) {
  const [progress,setProgress]=useState(saved || {step:0,revision:0,dismissed:false,completed:false});
  const [open,setOpen]=useState(false); const [busy,setBusy]=useState(false); const [error,setError]=useState('');
  const [missing,setMissing]=useState(false);
  const heading=useRef(null); const opener=useRef(null);
  const wasOpen=useRef(false);
  useEffect(()=>{
    if(open){heading.current?.focus({preventScroll:true});heading.current?.scrollIntoView({block:'nearest',behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'auto'});}
    else if(wasOpen.current)opener.current?.focus();
    wasOpen.current=open;
  },[open,progress.step]);
  const steps=tours[name] || tours.sales;
  const safeStep = Number.isInteger(progress.step) ? Math.max(0, Math.min(steps.length - 1, progress.step)) : 0;
  const step=steps[safeStep];
  useEffect(()=>{setMissing(!!step.target && !document.getElementById(step.target));},[open,progress.step,name]);
  async function save(next,close=false){if(busy)return;setBusy(true);setError('');
    try{const result=await api(`/workspace/onboarding/${name}`,'PATCH',{tour_version:version,revision:progress.revision,step:next.step,dismissed:next.dismissed,completed:next.completed});setProgress(result);if(close)setOpen(false);}
    catch(e){setError(e.status===409?'Tiến trình đã đổi trong một cửa sổ khác. Tải lại trước khi tiếp tục.':e.message);}
    finally{setBusy(false);}}
  return <section className="workspace-card"><h2>Hướng dẫn {name==='admin'?'quản lý':name==='developer'?'tích hợp backend':'chuyên viên'}</h2>
    <p>{progress.completed?'Đã hoàn thành hướng dẫn. Không kích hoạt kỳ hoặc cấp action.':progress.dismissed?'Đã bỏ qua; có thể tiếp tục bất kỳ lúc nào.':`Đang ở bước ${safeStep+1}/${steps.length}. Hướng dẫn là tùy chọn.`}</p>
    {!open && <div className="workspace-actions"><button ref={opener} onClick={()=>setOpen(true)}>{progress.revision?'Tiếp tục / xem lại':'Mở hướng dẫn'}</button><button disabled={busy} onClick={()=>save({step:0,dismissed:false,completed:false})}>Bắt đầu lại</button></div>}
    {open && <div aria-label={`Hướng dẫn ${name}`}><h3 ref={heading} tabIndex={-1}>{safeStep+1}. {step.title}</h3><p>{step.text}</p>
      {missing && <p role="status">Mục tiêu không có trên trang hiện tại. Bạn vẫn có thể tiếp tục hoặc mở trang liên quan.</p>}
      <Link href={step.href}>Mở trang liên quan</Link>
      <div className="workspace-actions"><button disabled={busy||safeStep===0} onClick={()=>save({step:safeStep-1,dismissed:false,completed:false})}>Quay lại</button>
        <button disabled={busy} onClick={()=>save({step:Math.min(safeStep+1,steps.length-1),dismissed:false,completed:safeStep===steps.length-1},safeStep===steps.length-1)}>{safeStep===steps.length-1?'Hoàn thành hướng dẫn':'Tiếp theo'}</button>
        <button disabled={busy} onClick={()=>save({...progress,step:safeStep,dismissed:true},true)}>Bỏ qua và lưu</button></div>
    </div>}
    {error && <div role="alert"><p>{error}</p><button onClick={reload}>Tải lại tiến trình</button></div>}
  </section>;
}
