import Link from "next/link";
import InfoPage, { styles } from "../../components/InfoPage";

export const metadata = {
  title: "Chính sách quyền riêng tư — HomeMatch",
  description: "Thông tin về dữ liệu tư vấn, cookie phiên, AI hỗ trợ chuyên viên và cách gửi yêu cầu liên quan đến quyền riêng tư tại HomeMatch.",
};

const sections = [
  ["data", "Thông tin được xử lý"], ["purpose", "Mục đích sử dụng"],
  ["storage", "Cookie và lưu trữ trên trình duyệt"], ["access", "Truy cập và dịch vụ hỗ trợ"],
  ["retention", "Lưu giữ dữ liệu"], ["requests", "Yêu cầu về dữ liệu của bạn"],
  ["use", "Thông tin và điều kiện sử dụng"],
];

export default function PrivacyPage() {
  return (
    <InfoPage eyebrow="Quyền riêng tư & sử dụng website" title="Hiểu dữ liệu của bạn. Chủ động khi sử dụng HomeMatch." description="Trang này mô tả nguyên tắc xử lý và bảo vệ dữ liệu người dùng, đối tác đại lý và các dịch vụ liên quan tại HomeMatch.">
      <p className={styles.meta}>Cập nhật lần cuối: <time dateTime="2026-10-05">05/10/2026</time></p>
      <div className={styles.policyLayout}>
        <nav className={styles.toc} aria-label="Mục lục chính sách"><h2>Nội dung chính</h2><ol>{sections.map(([id, title]) => <li key={id}><a href={`#${id}`}>{title}</a></li>)}</ol></nav>
        <article className={styles.article}>
          <section id="data"><h2>1. Thông tin được xử lý</h2><ul><li><strong>Dữ liệu đại lý:</strong> tài khoản và vai trò, tin đăng cấu trúc có quyền sử dụng, công việc phân tích, sổ sử dụng và chứng từ dịch vụ được xử lý theo phạm vi được cấp.</li><li><strong>Nhu cầu tìm nhà:</strong> khu vực, dự án, ngân sách, số phòng ngủ và các tiêu chí bạn chia sẻ.</li><li><strong>Nội dung tư vấn:</strong> tin nhắn, yêu cầu, phản hồi và các lựa chọn căn hộ gắn với phiên tư vấn.</li><li><strong>Thông tin liên hệ:</strong> số điện thoại hoặc thông tin khác khi bạn chủ động cung cấp trong yêu cầu liên hệ hoặc cuộc trò chuyện.</li><li><strong>Dữ liệu phiên và vận hành:</strong> mã phiên, trạng thái hội thoại và nhật ký phục vụ hoạt động, bảo mật, xử lý sự cố.</li></ul><p>Bạn có thể duyệt danh sách căn hộ mà không cần tài khoản khách hàng. Không gửi mật khẩu, mã OTP, thông tin thẻ ngân hàng hoặc bản chụp giấy tờ cá nhân trong cuộc trò chuyện.</p></section>
          <section id="purpose"><h2>2. Mục đích sử dụng</h2><p>Thông tin được xử lý để duy trì phiên tư vấn, hiểu tiêu chí tìm nhà, đề xuất căn hộ, tiếp nhận phản hồi và hỗ trợ chuyên viên trả lời. Nhật ký vận hành hỗ trợ kiểm tra lỗi và rà soát hoạt động hệ thống.</p></section>
          <section id="storage"><h2>3. Cookie và lưu trữ trên trình duyệt</h2><p>HomeMatch dùng cookie phiên để nhận diện phiên tư vấn và phiên đăng nhập của nhân viên. Cookie phiên khách hàng được cấu hình với thời hạn tối đa 7 ngày. Thời hạn cookie không phải thời hạn lưu giữ hội thoại.</p><p>Trình duyệt cũng có thể lưu tạm mã kết quả tư vấn và tùy chọn giao diện. Bạn có thể xóa hoặc chặn cookie trong cài đặt trình duyệt; việc này có thể làm mất khả năng tiếp tục phiên hiện tại nhưng không tự xóa dữ liệu đã lưu trên máy chủ.</p><p>Phông chữ và biểu tượng được phục vụ từ cùng website. Trình duyệt không cần kết nối Google Fonts để tải các tài nguyên này.</p></section>
          <section id="access"><h2>4. Truy cập và dịch vụ hỗ trợ</h2><p>Hệ thống phân quyền khách hàng, chuyên viên và quản trị viên. Chuyên viên phụ trách và nhân sự quản trị có thể truy cập thông tin trong phạm vi công việc được cấp quyền.</p><p>Khi tính năng AI được sử dụng, nội dung tư vấn có thể được xử lý bởi dịch vụ AI bên ngoài để trích xuất nhu cầu và hỗ trợ đề xuất. Luồng phân tích hội thoại có bước che một số thông tin nhận dạng trước khi gửi, nhưng không bảo đảm phát hiện mọi dữ liệu cá nhân trong văn bản tự do. Vì vậy, hãy chỉ chia sẻ thông tin cần thiết cho việc tìm nhà.</p></section>
          <section id="retention"><h2>5. Lưu giữ dữ liệu</h2><p>Nội dung hội thoại và thông tin tư vấn được lưu trên máy chủ để phục vụ hoạt động hệ thống. Đóng cuộc trò chuyện, đóng trình duyệt hay để cookie hết hạn không đồng nghĩa với việc xóa lịch sử tư vấn.</p><p>Dữ liệu được lưu trữ an toàn theo quy định. Đại lý có thể đọc <Link href="/docs/du-lieu">hướng dẫn xuất và kết thúc dịch vụ</Link> để tìm hiểu các mốc kỹ thuật và quy trình xử lý dữ liệu.</p></section>
          <section id="requests"><h2>6. Yêu cầu về dữ liệu của bạn</h2><p>Bạn có thể <Link href="/chat">nhắn cho chuyên viên trong cuộc tư vấn</Link> để gửi yêu cầu xem lại, chỉnh sửa hoặc xóa thông tin đã cung cấp. Nêu rõ yêu cầu và phiên tư vấn liên quan; tránh gửi thêm giấy tờ nhạy cảm nếu chưa có hướng dẫn phù hợp.</p><p>Tin nhắn yêu cầu sẽ được người phụ trách tiếp nhận và xử lý theo quy trình.</p></section>
          <section id="use"><h2>7. Thông tin và điều kiện sử dụng</h2><ul><li>Thông tin căn hộ, giá và tình trạng còn hàng cần được xác nhận với chuyên viên và bên có thẩm quyền trước khi giao dịch. Hình ảnh nếu có mang tính minh họa.</li><li>Ước tính tài chính dựa trên giả định đầu vào, không phải cam kết cấp tín dụng hay mức trả góp chính thức của ngân hàng.</li><li>Sử dụng website để tìm hiểu và trao đổi về căn hộ; không gửi nội dung giả mạo, quấy rối, mã độc hoặc cố truy cập dữ liệu của người khác.</li><li>Đọc ngày cập nhật và nội dung chính sách khi có phiên bản mới.</li></ul></section>
        </article>
      </div>
    </InfoPage>
  );
}
