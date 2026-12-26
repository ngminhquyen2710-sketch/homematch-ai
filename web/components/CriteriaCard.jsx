"use client";
import CriteriaSummary from "./CriteriaSummary";

export default function CriteriaCard({ profile, confirmed = false, onConfirm, onEdit, isCustomer = true, current = true, busy = false, disabled = false, version }) {
  if (!profile) return null;
  return <section className="buyer-criteria-card" aria-label="Bản tóm tắt nhu cầu">
    <div className="buyer-criteria-heading"><h2>{confirmed ? "Nhu cầu đã xác nhận" : "Kiểm tra nhu cầu của bạn"}</h2>{version != null && <span>Phiên bản {version}</span>}</div>
    <p>{!current ? "Bản này được lưu trong lịch sử. Hãy kiểm tra bản cập nhật trước khi xác nhận." : confirmed ? "Bạn đã xác nhận bản này. Chuyên viên kiểm tra đề xuất trước khi gửi; bạn có thể nhắn tin để sửa nhu cầu." : "Đọc cả điều kiện bắt buộc, ưu tiên và điểm cần làm rõ. Nếu chưa đúng, hãy gửi nội dung cần sửa cho chuyên viên."}</p>
    <CriteriaSummary profile={profile} />
    {isCustomer && current && <div className="buyer-criteria-actions">
      {!confirmed && <button type="button" onClick={onConfirm} className="btn btn-primary" disabled={busy || disabled}>{busy ? "Đang xác nhận..." : "Xác nhận nhu cầu"}</button>}
      {onEdit && <button type="button" onClick={onEdit} className="btn btn-outline" disabled={busy}>Sửa nhu cầu</button>}
    </div>}
  </section>;
}
