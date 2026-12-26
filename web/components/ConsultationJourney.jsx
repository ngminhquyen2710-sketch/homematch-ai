const steps = [
  ["Chia sẻ nhu cầu", "Khu vực, ngân sách và điều bạn cần ở một căn hộ."],
  ["Kiểm tra cách hiểu", "Xác nhận hoặc sửa bản tóm tắt nhu cầu."],
  ["Chuyên viên kiểm tra", "AI hỗ trợ phân tích; chuyên viên rà soát đề xuất."],
  ["Nhận đề xuất", "Xem lý do, đánh đổi và trao đổi tiếp."],
];

export default function ConsultationJourney({ currentStep, compact = false }) {
  return <ol className={`consultation-journey${compact ? " compact" : ""}`} aria-label="Quy trình tư vấn tìm nhà">
    {steps.map(([title, description], index) => <li key={title} aria-current={currentStep === index ? "step" : undefined}>
      <span className="journey-number" aria-hidden="true">{index + 1}</span>
      <div><strong>{title}</strong>{!compact && <p>{description}</p>}</div>
    </li>)}
  </ol>;
}
