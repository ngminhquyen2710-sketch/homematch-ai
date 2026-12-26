"use client";
import Link from 'next/link';
import { ResourceState, useResource } from '../../components/Workspace';
import OnboardingTour from '../../components/OnboardingTour';
import '../workspace/workspace.css';

export default function Page(){
  const resource=useResource('/workspace/onboarding');const data=resource.data;const checklist=data?.checklist;
  const labels=[['terms_and_data_rights','Điều khoản và quyền sử dụng dữ liệu'],['inventory_mapping','Kho cấu trúc và ánh xạ nguồn'],['safe_policy','Chính sách an toàn'],['sandbox_contract','Bài tập hợp đồng API sandbox'],['human_review','Quy trình duyệt kết quả của đại lý']];
  return <main className="workspace"><p className="workspace-eyebrow">HOMEMATCH · THIẾT LẬP DỊCH VỤ</p><h1>Chuẩn bị tích hợp và kích hoạt</h1><ResourceState resource={resource}/>
    {data && <><section id="setup-checklist" className="workspace-card"><h2>Checklist thiết lập hệ thống</h2><p>Hoàn thành các bước hướng dẫn và thiết lập đội ngũ để sẵn sàng vận hành hệ thống.</p>
      <ul><li>{checklist.verified_owner?'Đã xác minh':'Chưa xác minh'} · Email Owner đang hoạt động</li>
        <li>{!checklist.finance_visible?'Owner kiểm tra trong thanh toán':checklist.payment_received?'Đã đối soát khoản đầu':'Chưa có khoản đầu đủ điều kiện'} · Thanh toán</li>
        <li>{checklist.readiness?.integration_owner?'Đã ghi nhận: '+checklist.readiness.integration_owner:'Chưa xác minh · Cần Owner kiểm tra'} · Người phụ trách tích hợp</li>
        {labels.map(([key,label])=><li key={key}>{checklist.readiness?.[key]?'Đã xác minh vận hành':'Chưa xác minh · Cần Owner kiểm tra'} · {label}</li>)}</ul>
      <p>Môi trường sandbox cung cấp dữ liệu thử nghiệm để bạn kiểm tra luồng tích hợp trước khi đi vào hoạt động chính thức.</p>
      <div className="workspace-actions"><Link href="/workspace/billing">Kích hoạt dịch vụ (Owner)</Link><Link href="/workspace">Quay lại Dashboard</Link></div>
    </section>{data.applicable_tours.map(name=><OnboardingTour key={`${name}:${data.progress.find(p=>p.tour===name)?.revision || 0}`} name={name} saved={data.progress.find(p=>p.tour===name)} version={data.tour_version} reload={resource.reload}/>)}
    {!data.applicable_tours.length && <p>Chưa có hướng dẫn riêng cho vai trò hiện tại. Bạn có thể tham khảo thêm tài liệu hệ thống để bắt đầu.</p>}</>}
    <button disabled={resource.loading} onClick={resource.reload}>Làm mới trạng thái thiết lập</button>
  </main>;
}
