import Link from 'next/link';
import { AgencySite, DemoContact } from '../../components/AgencySite';
export const dynamic='force-dynamic';
export const metadata={title:'Trải nghiệm hệ thống — HomeMatch'};

export default function Page(){return <AgencySite title="Trải nghiệm quy trình hoàn chỉnh trên môi trường thử nghiệm">
  <div className="hm-demo-journeys"><section className="workspace-card"><p className="hm-kicker">01 / GIAO DIỆN THAM CHIẾU</p><h2>Kho, hình ảnh và tư vấn hiện có</h2><p>Trải nghiệm trực quan toàn bộ tính năng: danh mục căn hộ, bộ lọc thông minh, tư vấn trực tiếp và quy trình phê duyệt đề xuất.</p>
    <div className="workspace-actions"><Link href="/">Trải nghiệm giao diện tìm nhà</Link><Link href="/homes">Xem danh mục căn hộ</Link><Link href="/chat">Thử nghiệm luồng tư vấn</Link><Link href="/staff/login">Đăng nhập tài khoản thử nghiệm</Link></div>
    <p>Môi trường sandbox có tài khoản và hạn mức sử dụng được cấp riêng để bạn trải nghiệm đầy đủ các tính năng.</p>
    <Link href="/demo/payment">Trải nghiệm thanh toán VNPay mô phỏng</Link>
  </section><section className="workspace-card"><p className="hm-kicker">02 / TÍCH HỢP HỆ THỐNG</p><h2>Chuẩn bị môi trường cho đại lý</h2><p>Nhận lời mời, xác minh Owner và người phụ trách để chuẩn bị môi trường thử nghiệm với đầy đủ phân quyền và quy trình vận hành cho đại lý.</p></section></div><DemoContact/>
</AgencySite>;}
