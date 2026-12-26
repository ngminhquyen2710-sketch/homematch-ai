import Link from '../../components/BuyerLink';
import InfoPage, { styles } from "../../components/InfoPage";

export const metadata = {
  title: "Giới thiệu HomeMatch — Tìm căn hộ, kết nối chuyên viên",
  description: "Tìm hiểu cách HomeMatch kết nối tìm kiếm căn hộ, tư vấn trực tiếp và AI hỗ trợ chuyên viên để giúp bạn khám phá lựa chọn phù hợp.",
};

const features = [
  ["tune", "Tìm theo nhu cầu của bạn", "Lọc căn hộ theo khu vực, dự án, khoảng giá và số phòng ngủ. Xem thông tin từng căn để thu hẹp lựa chọn trước khi trao đổi."],
  ["forum", "Trao đổi cùng chuyên viên", "Bắt đầu cuộc trò chuyện ngay trên website. Chia sẻ nhu cầu, đặt câu hỏi và nhận tư vấn trực tiếp từ chuyên viên phụ trách."],
  ["auto_awesome", "AI hỗ trợ phía sau", "Chuyên viên ứng dụng AI để phân tích dữ liệu và chuẩn hóa đề xuất trước khi gửi tới bạn."],
];

export default function AboutPage() {
  return (
    <InfoPage eyebrow="Về HomeMatch" title="Một nơi để tìm căn hộ. Một người để cùng bạn lựa chọn." description="Nền tảng hỗ trợ tìm kiếm căn hộ, trao đổi cùng chuyên viên và nhận đề xuất phù hợp với nhu cầu thực tế.">
      <div className={styles.banner}>
        <span className="material-symbols-outlined" aria-hidden="true">handshake</span>
        <div><strong>Công nghệ hỗ trợ. Con người đồng hành.</strong><p>Bạn trao đổi trực tiếp cùng chuyên viên, trong khi HomeMatch tự động tổng hợp dữ liệu để buổi tư vấn tập trung trọn vẹn vào nhu cầu của bạn.</p></div>
      </div>
      <section className={styles.section} aria-labelledby="features">
        <p className={styles.eyebrow}>HomeMatch giúp bạn như thế nào?</p>
        <h2 id="features">Từ khám phá đến một cuộc tư vấn có định hướng</h2>
        <div className={styles.grid}>{features.map(([icon, title, text]) => (
          <article className={styles.card} key={title}><span className="material-symbols-outlined" aria-hidden="true">{icon}</span><h3>{title}</h3><p>{text}</p></article>
        ))}</div>
      </section>
      <section className={styles.section} aria-labelledby="journey">
        <p className={styles.eyebrow}>Cách bắt đầu</p>
        <h2 id="journey">Ba bước, theo nhịp của bạn</h2>
        <ol className={`${styles.grid} ${styles.steps}`}>
          <li className={styles.card}><h3>Khám phá căn hộ</h3><p>Chọn bộ lọc phù hợp và xem mô tả, hình ảnh, giá tham khảo của những căn bạn quan tâm.</p></li>
          <li className={styles.card}><h3>Chia sẻ ưu tiên</h3><p>Cho chuyên viên biết ngân sách, khu vực mong muốn và điều quan trọng với bạn khi tìm nhà.</p></li>
          <li className={styles.card}><h3>Đánh giá và lựa chọn</h3><p>Trao đổi chi tiết về danh sách đề xuất, nhận thêm tư vấn và khảo sát thực tế trước khi đưa ra quyết định.</p></li>
        </ol>
      </section>
      <section className={styles.section} aria-labelledby="transparency">
        <h2 id="transparency">Thông tin rõ ràng để bạn chủ động quyết định</h2>
        <p>Giá, tình trạng căn hộ và thông tin đăng tải có thể thay đổi. Hình ảnh mang tính minh họa. Hãy xác nhận thông tin, hồ sơ pháp lý và điều kiện giao dịch với bên liên quan trước khi quyết định. Ước tính khoản vay chỉ là thông tin tham khảo.</p>
      </section>
      <section className={styles.cta} aria-labelledby="start">
        <h2 id="start">Bắt đầu từ căn hộ bạn đang tìm</h2><p>Khám phá danh sách hoặc trao đổi với chuyên viên về nhu cầu của bạn.</p>
        <div className={styles.actions}><Link className="btn btn-primary" href="/homes">Khám phá căn hộ</Link><Link className="btn btn-outline" href="/chat">Chat với chuyên viên</Link></div>
      </section>
    </InfoPage>
  );
}
