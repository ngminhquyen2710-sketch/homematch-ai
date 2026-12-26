import Link from 'next/link';
import { AgencySite, DemoContact } from '../../components/AgencySite';
import SubscriptionPlans from '../../components/SubscriptionPlans';
import plans from '../../lib/subscription-plans.json';
export const dynamic='force-dynamic';
export const metadata={title:'Các gói dịch vụ HomeMatch'};

export default function Page(){return <AgencySite title="Chọn gói phù hợp với đội ngũ của bạn">
  <p>Từ môi giới độc lập đến đại lý nhiều nhóm. Mỗi gói gồm kỳ dịch vụ 30 ngày, kho tin, thành viên và lượt phân tích AI.</p>
  <SubscriptionPlans plans={plans}/>
  <p>Giá niêm yết cho kỳ đầu; giá gia hạn hiển thị riêng ở từng gói. Thuế và hóa đơn chứng từ được thể hiện chi tiết trên báo giá và hợp đồng.</p>
  <section className="workspace-card hm-price-steps"><h2>Thanh toán, thiết lập và kích hoạt</h2><ol><li>Chọn gói, chốt báo giá, quyền dữ liệu và điều khoản.</li><li>Chuyển khoản theo hướng dẫn đã xác minh; vận hành đối soát độc lập.</li><li>Sau khi hoàn tất thanh toán, đại lý có 7 ngày để thiết lập hệ thống.</li><li>Owner kiểm tra cấu hình và kích hoạt: chu kỳ 30 ngày cùng hạn mức gói dịch vụ sẽ bắt đầu tính từ thời điểm này.</li></ol><p>Chọn gói khác cho kỳ kế tiếp tại trang thanh toán. Gia hạn sớm sẽ bắt đầu áp dụng khi kết thúc kỳ hiện tại; hủy gia hạn vẫn bảo lưu đầy đủ quyền lợi đến hết kỳ đã thanh toán.</p><Link href="/demo/payment">Thử toàn bộ luồng với VNPay mô phỏng</Link></section>
  <section className="workspace-card"><h2>Lượt phân tích và thời hạn dữ liệu</h2><p>Mỗi yêu cầu phân tích đều lưu vết phiên bản đầu vào, kho dữ liệu và chính sách áp dụng để tiện đối soát. Thao tác thủ công, yêu cầu thất bại, lượt thử lại trùng lặp và tìm kiếm cấu trúc đều không trừ lượt phân tích. Nếu phản hồi từ nhà cung cấp bị gián đoạn, hệ thống sẽ bảo lưu số dư của bạn.</p><p>Tất cả các gói hỗ trợ tối đa 12.000 ký tự đầu vào cho mỗi lượt phân tích. Chính sách lưu trữ sau khi hết hạn chu kỳ: 7 ngày đầu cho phép thao tác thủ công, đến ngày thứ 30 hỗ trợ đọc và tự xuất dữ liệu, đến ngày thứ 60 hỗ trợ Owner xuất dữ liệu theo yêu cầu.</p></section>
  <DemoContact/>
</AgencySite>;}
