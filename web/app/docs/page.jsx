import SessionLink from '../../components/SessionLink';
import Link from 'next/link';
import DocumentationShell from '../../components/DocumentationShell';
import { guides, guideItems } from '../../lib/guides';
export const metadata = {title:'Hướng dẫn sử dụng — HomeMatch'};
export default function DocumentationPage() {
  return <DocumentationShell title="Tài liệu sử dụng HomeMatch" description="Hướng dẫn từng công việc cho chủ đại lý và chuyên viên tư vấn. Chọn một chủ đề để đọc các bước thực hiện và điều kiện cần kiểm tra." items={guideItems} toc={[{id:'bat-dau',title:'Bắt đầu'},{id:'chu-dai-ly',title:'Chủ đại lý & quản trị'},{id:'chuyen-vien',title:'Chuyên viên tư vấn'}]}>
    <section id="bat-dau"><h2>Bắt đầu với hệ thống</h2><p>Nếu bạn mới tìm hiểu, <Link href="/agency/about">đọc giới thiệu HomeMatch</Link> và <Link href="/demo">xem demo mô phỏng</Link>. Khi được cấp lời mời, xác minh danh tính rồi thiết lập workspace của đại lý.</p><ol><li>Hiểu phạm vi và quyền sử dụng dữ liệu.</li><li>Xác minh lời mời, kiểm tra vai trò hiện hành.</li><li>Thử sandbox bằng dữ liệu tổng hợp và ngân sách được cấp.</li><li>Kiểm tra readiness trước khi dùng dữ liệu thật hoặc kích hoạt kỳ.</li></ol><Link href="/docs/bat-dau">Đọc hướng dẫn bắt đầu đầy đủ →</Link></section>
    <section id="chu-dai-ly"><h2>Chủ đại lý và quản trị</h2><p>Quản lý thành viên, chính sách AI và kỳ dịch vụ trong <SessionLink plainWhenSignedOut href="/workspace">workspace</SessionLink>. Mỗi thao tác yêu cầu quyền riêng; Owner xác minh lại cho thao tác nhạy cảm.</p><Link href="/docs/chu-dai-ly">Đọc quy trình quản trị →</Link></section><section id="chuyen-vien"><h2>Chuyên viên trong demo tham chiếu</h2><p>Nhận tư vấn được phân công, xác nhận nhu cầu, kiểm tra dữ kiện và duyệt bản nháp trước khi phát hành. <Link href="/docs/chuyen-vien">Đọc quy trình chuyên viên</Link>.</p></section>
    <h2>Tra cứu theo công việc</h2><div className="hm-docs-link-list">{guides.filter(guide => guide.slug !== 'tich-hop').map(guide => <Link key={guide.slug} href={`/docs/${guide.slug}`} id={['su-dung','thanh-toan','du-lieu','tro-giup'].includes(guide.slug) ? guide.slug : undefined}>{guide.title}<span aria-hidden="true">→</span></Link>)}</div>
  </DocumentationShell>;
}
