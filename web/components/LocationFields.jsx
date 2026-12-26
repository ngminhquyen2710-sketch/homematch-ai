"use client";
import CustomSelect, { normalizeSearch } from "./CustomSelect";
import provinces from "../lib/vietnam-divisions.json";

const cityKey = name => normalizeSearch(name).replace(/^(thanh pho|tinh|tp\.?)\s*/, "").replace(/^hcm$/, "ho chi minh").trim();

export default function LocationFields({ city, district, onChange, disabled }) {
  const province = provinces.find(p => cityKey(p.name) === cityKey(city));
  const cityOptions = provinces.map(p => ({value: p.name, label: p.name}));
  // Preserve imported spellings until the user explicitly changes location.
  if (city && !cityOptions.some(p => p.value === city)) cityOptions.unshift({value: city, label: city});
  const districtOptions = (province?.districts || []).map(d => ({value: d.name, label: d.name}));
  if (district && !districtOptions.some(d => d.value === district)) districtOptions.unshift({value: district, label: district});
  return <>
    <div className="staff-form-group">
      <label htmlFor="property-city" className="staff-label">Thành phố</label>
      <CustomSelect id="property-city" ariaLabel="Thành phố" variant="form" searchable searchPlaceholder="Tìm tỉnh / thành phố..."
        value={city || ""} disabled={disabled} onChange={next => onChange({city: next, district: ""})}
        options={[{value: "", label: "Chọn tỉnh / thành phố"}, ...cityOptions]} />
      <small>Danh mục tỉnh/thành, quận/huyện trước 07/2025.</small>
    </div>
    <div className="staff-form-group">
      <label htmlFor="property-district" className="staff-label">Quận / huyện</label>
      <CustomSelect id="property-district" ariaLabel="Quận / huyện" variant="form" searchable searchPlaceholder="Tìm quận / huyện..."
        value={district || ""} disabled={disabled || !city} onChange={next => onChange({district: next})}
        options={[{value: "", label: city ? "Chọn quận / huyện" : "Chọn thành phố trước"}, ...districtOptions]} />
    </div>
  </>;
}
