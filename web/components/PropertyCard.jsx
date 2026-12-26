"use client";
import MediaImage from "./MediaImage";
import Link from './BuyerLink';
import { usePathname } from 'next/navigation';
import { formatBillion, formatPerM2, formatArea } from "../lib/api";

function formatDistrict(d, projectId) {
  if (!d) {
    if (projectId === "P1") return "Bình Thạnh";
    if (projectId === "P2") return "TP. Thủ Đức";
    if (projectId === "P3") return "Bình Chánh";
    return "Chưa có khu vực";
  }
  const norm = d.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]/g, "");
  if (norm.includes("thuduc")) return "TP. Thủ Đức";
  if (norm.includes("binhthanh")) return "Bình Thạnh";
  if (norm.includes("binhchanh")) return "Bình Chánh";
  return d;
}

export default function PropertyCard({ unit, featured = false }) {
  const pathname = usePathname();
  const agencyPrefix = pathname?.match(/^\/agencies\/[a-z0-9][a-z0-9-]{0,63}(?=\/|$)/)?.[0] || '';
  if (!unit) return null;

  const photo = unit.media?.[0];
  const districtName = formatDistrict(unit.district, unit.project_id);
  const projectName = unit.project_name || (unit.property_type === "HOUSE" ? "Nhà riêng" : "Căn hộ");

  const balconyDirection = {
    N: "Bắc",
    S: "Nam",
    E: "Đông",
    W: "Tây",
    NE: "Đông Bắc",
    SE: "Đông Nam",
    NW: "Tây Bắc",
    SW: "Tây Nam",
  }[unit.property_type === "HOUSE" ? unit.entrance_direction : unit.balcony] || "Chưa rõ hướng";

  return (
    <div className="property-card group">
      <Link href={`${agencyPrefix}/homes/${unit.id}`} className="card-media" aria-label={`Xem chi tiết căn hộ ${unit.id}`}>
        <MediaImage
          photo={photo}
          alt={`Căn hộ ${unit.id} - ${projectName}`}
          loading="lazy"
          className="card-media-img"
        />
        <div className="card-badge-container">
          {featured ? (
            <span className="card-badge card-badge-gold">
              <span className="material-symbols-outlined" style={{ fontSize: "14px" }}>star</span>
              <span>Độc quyền HomeMatch</span>
            </span>
          ) : (
            <span className={`card-badge ${unit.availability === "AVAILABLE" ? "card-badge-available" : "card-badge-held"}`}>
              <span className="material-symbols-outlined" style={{ fontSize: "14px" }}>
                {unit.availability === "AVAILABLE" ? "check_circle" : "schedule"}
              </span>
              <span>{unit.availability === "AVAILABLE" ? "Đang bán" : unit.availability === "HELD" ? "Đang giữ chỗ" : unit.availability === "SOLD" ? "Đã bán" : "Chưa xác minh"}</span>
            </span>
          )}
          {photo?.is_illustration && <span className="card-tag">Ảnh minh họa</span>}
        </div>
      </Link>

      <div className="card-body">
        <div className="card-project-eyebrow">{projectName}</div>

        <h3 className="card-title">
          <Link href={`${agencyPrefix}/homes/${unit.id}`}>
            {unit.title || `${projectName} · ${unit.id}`}
          </Link>
        </h3>

        <div className="card-location">
          <span className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>location_on</span>
          <span>{[districtName, unit.city].filter(Boolean).join(", ")}</span>
        </div>

        <div className="card-specs-grid">
          <div className="spec-tile">
            <span className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>bed</span>
            <span>{unit.bedrooms == null ? "Chưa rõ phòng ngủ" : `${unit.bedrooms} PN`}</span>
          </div>
          <div className="spec-tile">
            <span className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>square_foot</span>
            <span>{formatArea(unit.area)}</span>
          </div>
          <div className="spec-tile">
            <span className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>apartment</span>
            <span>{unit.property_type === "HOUSE" ? (unit.storeys == null ? "Chưa rõ số tầng" : `${unit.storeys} tầng`) : (unit.floor == null ? "Chưa rõ tầng" : `Tầng ${unit.floor}`)}</span>
          </div>
          <div className="spec-tile">
            <span className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>explore</span>
            <span>{balconyDirection}</span>
          </div>
        </div>

        <div className="card-price-row">
          <div>
            <span className="card-price-value">{formatBillion(unit.price)}</span>
          </div>
          <span className="card-price-m2">{formatPerM2(unit.price, unit.area)}</span>
        </div>

        <div className="card-actions-grid">
          <Link href={`${agencyPrefix}/homes/${unit.id}`} className="btn btn-outline card-btn">
            Xem chi tiết
          </Link>
          <Link href={`/chat?unit_id=${unit.id}`} className="btn btn-primary card-btn">
            <span className="material-symbols-outlined" style={{ fontSize: "15px" }}>chat</span>
            <span>Chat về căn này</span>
          </Link>
        </div>
      </div>
    </div>
  );
}
