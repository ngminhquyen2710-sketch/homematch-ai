"use client";
import { useEffect, useState } from "react";
import { api, labels } from "../lib/api";

const number = value => new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(Number(value));
const money = value => `${number(value)} VNĐ`;
const directions = { NE: "Đông Bắc", SE: "Đông Nam", NW: "Tây Bắc", SW: "Tây Nam" };

export default function CriteriaSummary({ profile }) {
  const [projects, setProjects] = useState([]);
  const hasProjects = Boolean(profile?.project_ids?.length);
  useEffect(() => {
    if (!hasProjects) return;
    let active = true;
    api("/catalog/projects").then(result => { if (active) setProjects(result.projects || []); }).catch(() => {});
    return () => { active = false; };
  }, [hasProjects]);
  if (!profile) return null;
  const present = value => value !== null && value !== undefined && value !== "";
  const hard = [
    ["Khu vực", profile.districts?.length?profile.districts.join(', '):null],
    ["Thành phố", profile.cities?.length ? profile.cities.join(', ') : null],
    ["Loại nhà", ({HOUSE:'Nhà riêng',APARTMENT:'Căn hộ'})[profile.property_type] || null],
    ["Số tầng nhà tối thiểu", present(profile.min_storeys) ? number(profile.min_storeys) : null],
    ["Số phòng ngủ tối thiểu", present(profile.bedrooms) ? `${number(profile.bedrooms)} phòng ngủ` : null],
    ["Diện tích tối thiểu", present(profile.min_area) ? `${number(profile.min_area)} m²` : null],
    ["Tầng thấp nhất", present(profile.min_floor) ? number(profile.min_floor) : null],
    ["Tầng cao nhất", present(profile.max_floor) ? number(profile.max_floor) : null],
    ["Hướng ban công", profile.balcony ? directions[profile.balcony] || labels[profile.balcony] || profile.balcony : null],
    ["Dự án", profile.project_ids?.length ? profile.project_ids.map(id => projects.find(project => project.id === id)?.name || `Mã dự án ${id}`).join(", ") : null],
    ["Tiện ích bắt buộc", profile.must_amenities?.length ? profile.must_amenities.map(value => labels[value] || value).join(", ") : null],
  ].filter(([, value]) => value !== null);
  const unknowns = [...new Set([...(profile.unresolved_hard || []), ...(profile.unknown || []), ...(profile.unresolved_fees || [])])];
  const finance = profile.loan_requested ? [
    ["Tiền tự có", present(profile.cash) ? money(profile.cash) : "Chưa cung cấp"],
    ["Lãi suất minh họa", present(profile.annual_rate_pct) ? `${number(profile.annual_rate_pct)}%/năm` : "Chưa xác định"],
    ["Kỳ hạn", present(profile.months) ? `${number(profile.months)} tháng` : "Chưa xác định"],
  ] : [];
  return <div className="criteria-summary">
    {present(profile.budget) && <section><h3>Ngân sách</h3><dl>
      <div><dt>Số tiền</dt><dd>{money(profile.budget)}</dd></div>
      <div><dt>Phạm vi</dt><dd>{({PROPERTY_PRICE:'Chỉ giá nhà',ALL_IN:'Trọn gói, gồm chi phí mua'})[profile.budget_basis] || 'Chưa rõ phạm vi'}</dd></div>
      <div><dt>Giới hạn</dt><dd>{({FIRM:'Bắt buộc · Không vượt giới hạn',FLEXIBLE:'Ưu tiên · Có thể trao đổi thêm'})[profile.budget_limit] || 'Cần làm rõ giới hạn'}</dd></div>
      {present(profile.property_price_cap) && <div><dt>Trần giá nhà đã thống nhất</dt><dd>{money(profile.property_price_cap)}</dd></div>}
    </dl></section>}
    <section><h3>Bắt buộc</h3>{hard.length ? <dl>{hard.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl> : <p>Chưa có điều kiện bắt buộc được ghi nhận.</p>}</section>
    <section><h3>Ưu tiên</h3><p>{profile.preferences?.length ? profile.preferences.map(value => labels[value] || value).join(", ") : "Chưa có ưu tiên riêng được ghi nhận."}</p></section>
    <section><h3>Cần làm rõ</h3>{unknowns.length ? <ul>{unknowns.map(value => <li key={value}>{labels[value] || value}</li>)}</ul> : <p>Chưa ghi nhận điểm cần làm rõ. Bạn vẫn có thể bổ sung hoặc sửa nhu cầu.</p>}</section>
    {finance.length > 0 && <section><h3>Minh họa vay theo yêu cầu</h3><dl>{finance.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><p>Các giả định này dùng để minh họa, không phải cam kết cho vay.</p></section>}
  </div>;
}
