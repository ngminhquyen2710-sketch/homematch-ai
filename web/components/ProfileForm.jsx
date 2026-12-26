"use client";
import { useEffect, useState } from "react";
import { api, labels, formatBillion, formatMoneyNumber } from "../lib/api";
import CustomSelect from "./CustomSelect";

export default function ProfileForm({ value, onChange }) {
  const [projects,setProjects]=useState([]);
  const [projectError,setProjectError]=useState('');
  const [revision,setRevision]=useState(0);
  useEffect(() => { let active=true; setProjectError(''); api("/catalog/projects").then(r => {if(active) setProjects(r.projects);}).catch(error => {if(active)setProjectError(error.message);}); return () => {active=false;}; }, [revision]);
  function update(key, next) { onChange({ ...value, [key]: next }); }
  function toggle(key, option) {
    update(key, value[key].includes(option) ? value[key].filter(x => x !== option) : [...value[key], option]);
  }
  return <section>
    {projectError && <p role="alert">Chưa tải được danh sách dự án: {projectError} <button type="button" onClick={() => setRevision(value => value + 1)}>Tải lại dự án</button></p>}
    <p>Để trống nếu khách chưa biết hoặc từ chối cung cấp. Chỉ đánh dấu điều kiện bắt buộc khi đã xác nhận với khách.</p>
    <div className="fields">{[
      ["budget", 1, 100000000000, 1], ["bedrooms", 1, 6, 1], ["min_area", 1, 1000, 0.01],
      ["min_floor", 0, 80, 1], ["max_floor", 0, 80, 1]
    ].map(([key, min, max, step]) => (
      <label key={key}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>{labels[key]}</span>
          {key === "budget" && value.budget && (
            <span style={{ fontSize: "11px", color: "var(--primary)", fontWeight: 600 }}>
              {formatBillion(value.budget)}
            </span>
          )}
          {key === "min_area" && value.min_area && (
            <span style={{ fontSize: "11px", color: "var(--primary)", fontWeight: 600 }}>
              {Number(value.min_area).toFixed(2)} m²
            </span>
          )}
        </div>
        <input
          type={key === "budget" ? "text" : "number"}
          inputMode={key === "budget" ? "numeric" : "decimal"}
          min={min}
          max={max}
          step={step}
          value={value[key] == null ? "" : key === "budget" ? formatMoneyNumber(value[key]) : value[key]}
          onChange={e => {
            const next = key === "budget" ? e.target.value.replace(/,/g, "").split(".")[0].replace(/[^0-9]/g, "") : e.target.value;
            update(key, next === "" ? null : Number(next));
          }}
          onBlur={() => {
            if (key === "min_area" && value.min_area != null) {
              update("min_area", Number(Number(value.min_area).toFixed(2)));
            }
          }}
        />
      </label>
    ))}</div>
    <div>
      <label style={{ display: "block", marginBottom: "0.35rem", fontSize: "0.85rem", fontWeight: 600 }}>Hướng ban công bắt buộc</label>
      <CustomSelect
        value={value.balcony || ""}
        onChange={val => update("balcony", val || null)}
        options={[
          { value: "", label: "Chưa xác định" },
          { value: "N", label: "Hướng Bắc (N)" },
          { value: "S", label: "Hướng Nam (S)" },
          { value: "E", label: "Hướng Đông (E)" },
          { value: "W", label: "Hướng Tây (W)" },
          { value: "NE", label: "Hướng Đông Bắc (NE)" },
          { value: "SE", label: "Hướng Đông Nam (SE)" },
          { value: "NW", label: "Hướng Tây Bắc (NW)" },
          { value: "SW", label: "Hướng Tây Nam (SW)" },
        ]}
        variant="form"
        ariaLabel="Hướng ban công bắt buộc"
      />
    </div>
    <fieldset><legend>Dự án bắt buộc (để trống để tìm tất cả)</legend>
      {projects.map(p => <label className="check" key={p.id}><input type="checkbox" checked={value.project_ids.includes(p.id)} onChange={() => toggle("project_ids", p.id)}/>{p.name} · {p.district}</label>)}
    </fieldset>
    <fieldset><legend>Tiện ích bắt buộc</legend>{["pool","park","school","gym","supermarket","parking","playground"].map(p =>
      <label className="check" key={p}><input type="checkbox" checked={value.must_amenities.includes(p)} onChange={() => toggle("must_amenities",p)}/>{labels[p]}</label>)}</fieldset>
    <fieldset><legend>Ưu tiên mềm (không loại căn)</legend>{["pool","park","school","high_floor","east"].map(p =>
      <label className="check" key={p}><input type="checkbox" checked={value.preferences.includes(p)} onChange={() => toggle("preferences",p)}/>{labels[p]}</label>)}</fieldset>
    {["unknown", "unresolved_hard"].map(key => <label key={key}>{key === "unknown" ? "Điểm chưa rõ (mỗi dòng một điểm)" : "Điều kiện bắt buộc chưa hỗ trợ — cần làm rõ với khách"}
      <textarea value={value[key].join("\n")} onChange={e => update(key, e.target.value.split("\n").filter(Boolean))}/></label>)}
    <label className="check"><input type="checkbox" checked={value.loan_requested} onChange={e => update("loan_requested",e.target.checked)}/>Khách đã yêu cầu hoặc đồng ý xem minh họa vay</label>
    {value.loan_requested && <div className="fields">{[["cash","Tiền tự có (VND)",0,100000000000,1],["annual_rate_pct","Lãi suất minh họa (%/năm)",0,30,0.01],["months","Kỳ hạn (tháng)",1,480,1]].map(([key,text,min,max,step]) =>
      <label key={key}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>{text}</span>
          {key === "cash" && value.cash && (
            <span style={{ fontSize: "11px", color: "var(--primary)", fontWeight: 600 }}>
              {formatBillion(value.cash)}
            </span>
          )}
          {key === "annual_rate_pct" && value.annual_rate_pct != null && (
            <span style={{ fontSize: "11px", color: "var(--primary)", fontWeight: 600 }}>
              {Number(value.annual_rate_pct).toFixed(2)}%
            </span>
          )}
        </div>
        <input
          type={key === "cash" ? "text" : "number"}
          inputMode={key === "cash" ? "numeric" : "decimal"}
          min={min}
          max={max}
          step={step}
          value={value[key] == null ? "" : key === "cash" ? formatMoneyNumber(value[key]) : value[key]}
          onChange={e => {
            const next = key === "cash" ? e.target.value.replace(/,/g, "").split(".")[0].replace(/[^0-9]/g, "") : e.target.value;
            update(key, next === "" ? null : Number(next));
          }}
          onBlur={() => {
            if (key === "annual_rate_pct" && value.annual_rate_pct != null) {
              update("annual_rate_pct", Number(Number(value.annual_rate_pct).toFixed(2)));
            }
          }}
        />
      </label>)}</div>}
  </section>;
}
