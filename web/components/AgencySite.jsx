import Link from 'next/link';
import '../app/workspace/workspace.css';

export function AgencySite({ title, children }) {
  return <main className="hm-public workspace"><p className="hm-kicker">HOMEMATCH / DỊCH VỤ CHO ĐẠI LÝ</p><h1>{title}</h1>{children}</main>;
}

export function DemoContact() {
  const email = process.env.HM_DEMO_CONTACT_EMAIL || '';
  const owner = process.env.HM_DEMO_CONTACT_OWNER || '';
  const verified = process.env.HM_DEMO_CONTACT_VERIFIED === 'true' && owner.trim()
    && /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(email);
  return <section className="workspace-card"><h2>Trao đổi pilot đại lý</h2>
    {verified ? <><p>Người phụ trách: {owner}.</p><a href={`mailto:${email}?subject=${encodeURIComponent('Yêu cầu demo API HomeMatch')}`}>Mở email yêu cầu demo</a><p>Gửi mô tả tích hợp, không gửi dữ liệu khách hàng hoặc khóa bí mật. Email được gửi từ ứng dụng thư của bạn.</p></>
      : <><p>Email nhận yêu cầu demo: <strong>Sẽ cập nhật</strong>.</p><p>Người phụ trách: <strong>Sẽ cập nhật</strong>.</p></>}
    <p>Đã có lời mời được vận hành cấp? <Link href="/staff/accept">Xác minh lời mời</Link>.</p>
  </section>;
}
