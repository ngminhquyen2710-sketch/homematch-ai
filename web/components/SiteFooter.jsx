"use client";
import SessionLink from './SessionLink';
import Link from './BuyerLink';
import { usePathname } from 'next/navigation';
import Brand from './Brand';
import { buyerHref } from '../lib/agency';
import { isAgencyPath } from '../lib/site-navigation';
export default function SiteFooter() {
  const path = usePathname();
  if (['/staff','/dev','/workspace','/platform'].some(prefix => path === prefix || path.startsWith(`${prefix}/`)) || path==='/demo/payment' || path==='/payment/scan') return null;
  if (!isAgencyPath(path)) return <footer className="hm-footer"><div><Brand href={buyerHref('/',path)} caption="Tư vấn tìm nhà có AI hỗ trợ"/><p>Khám phá căn hộ, xem dữ kiện và trao đổi cùng chuyên viên tư vấn.</p><p>Thông tin và hình ảnh mang tính tham khảo. Kết quả tư vấn cần người phụ trách duyệt trước khi giao dịch thực tế.</p></div>
    <nav aria-label="Khám phá demo"><strong>Khám phá</strong><Link href="/">Trang chủ</Link><Link href="/homes">Căn hộ</Link><Link href="/#du-an">Dự án</Link><Link href="/chat">Tư vấn trực tuyến</Link></nav>
    <nav aria-label="Thông tin HomeMatch"><strong>HomeMatch</strong><Link href="/about">Giới thiệu HomeMatch</Link><Link href="/privacy">Quyền riêng tư</Link><Link href="/agency">Khu đại lý</Link><Link href="/staff/login">Đăng nhập chuyên viên</Link></nav></footer>;
  return <footer className="hm-footer"><div><Brand /><p>Tìm kiếm từ dữ kiện. Phân tích có kiểm duyệt.<br/>Không gian làm việc cho đại lý bất động sản.</p></div>
    <nav aria-label="Thông tin dịch vụ"><strong>Khu đại lý</strong><Link href="/agency">Tổng quan dịch vụ</Link><Link href="/agency/about">Giới thiệu hệ thống</Link><Link href="/for-agencies">Dành cho đại lý</Link><Link href="/pricing">Gói dịch vụ</Link><Link href="/">Về giao diện demo</Link><Link href="/privacy">Quyền riêng tư</Link></nav>
    <nav aria-label="Tài nguyên"><strong>Tài nguyên</strong><Link href="/docs">Hướng dẫn sử dụng</Link><SessionLink hideWhenSignedOut href="/onboarding">Checklist thiết lập</SessionLink><SessionLink hideWhenSignedOut href="/workspace">Workspace đại lý</SessionLink><Link href="/staff/login">Đăng nhập chuyên viên</Link></nav></footer>;
}
