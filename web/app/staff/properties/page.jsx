"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import MediaEditor from "../../../components/MediaEditor";
import LocationFields from "../../../components/LocationFields";
import MediaImage from "../../../components/MediaImage";
import { useStaff } from "../../../components/StaffShell";
import { staffApi, propertyDefaults, writePayload, allProjects } from "../../../lib/staff";
import { money, formatBillion } from "../../../lib/api";
import { amenityMentions } from "../../../lib/property-description";
import InventoryReadiness from '../../../components/InventoryReadiness';
import InventoryImport from '../../../components/InventoryImport';

export default function StaffPropertiesPage() {
  const { user } = useStaff();
  const isAdmin = user?.role === "ADMIN";

  const [properties, setUnits] = useState([]);
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(null);
  const [offset, setOffset] = useState(0);
  const [searchQuery, setSearchQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Projects list for select
  const [projectsList, setProjectsList] = useState([]);

  // Editor inline state
  const [editingUnit, setEditingUnit] = useState(null);
  const [isNew, setIsNew] = useState(false);
  const [draft, setDraft] = useState({ ...propertyDefaults });
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState(null);
  const [isConflict, setIsConflict] = useState(false);

  const [mediaBusy, setMediaBusy] = useState(false);

  // Read-only detail for Sale
  const [viewingUnit, setViewingUnit] = useState(null);

  const openerRef = useRef(null);

  const listGeneration = useRef(0);
  useEffect(() => () => { ++listGeneration.current; }, []);

  const loadUnits = useCallback(async (q = appliedQuery, off = offset) => {
    const generation = ++listGeneration.current;
    setLoading(true);
    setError(null);
    try {
      const res = await staffApi.list("properties", { q, offset: off });
      if (generation !== listGeneration.current) return;
      setUnits(res.items || []);
      setTotal(res.total || 0);
      setNextOffset(res.next_offset);
    } catch (err) {
      if (generation !== listGeneration.current) return;
      if ([401,403].includes(err.status)) { setUnits([]); setNextOffset(null); }
      setError(err.message || "Không thể tải danh sách bất động sản.");
    } finally {
      if (generation === listGeneration.current) setLoading(false);
    }
  }, [appliedQuery, offset]);

  useEffect(() => {
    loadUnits(appliedQuery, offset);
  }, [loadUnits, appliedQuery, offset]);

  useEffect(() => {
    async function fetchProjs() {
      try {
        const projs = await allProjects();
        setProjectsList(projs);
      } catch {
        // Ignore fallback
      }
    }
    fetchProjs();
  }, []);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setOffset(0);
    setAppliedQuery(searchQuery);
  };

  const handleOpenNew = (e) => {
    openerRef.current = e.currentTarget;
    setIsNew(true);
    const defaultProjId = null;
    setDraft({
      ...propertyDefaults,
      project_id: defaultProjId,
      price: String(Math.round(Number(propertyDefaults.price))),
      area: Number(propertyDefaults.area).toFixed(2),
      published: false,
      archived: false,
      media: [],
    });
    setFormError(null);
    setIsConflict(false);
    setMediaBusy(false);
    setEditingUnit(true);
  };

  const handleOpenEdit = (u, e) => {
    openerRef.current = e.currentTarget;
    setIsNew(false);
    setDraft({
      ...propertyDefaults,
      ...u,
      media: u.media_view || [],
      price: String(Math.round(Number(u.price))),
      area: Number(u.area).toFixed(2),
    });
    setFormError(null);
    setIsConflict(false);
    setMediaBusy(false);
    setEditingUnit(u);
  };

  const handleCloseEditor = () => {
    setEditingUnit(null);
    setIsNew(false);
    setFormError(null);
    setIsConflict(false);
    setMediaBusy(false);
    if (openerRef.current) {
      openerRef.current.focus();
    }
  };

  const handleSave = async (e) => {
    e.preventDefault();
    if (saving || mediaBusy || draft.media_migration_required) return;

    setSaving(true);
    setFormError(null);
    setIsConflict(false);

    try {
      // Validate numeric ranges according to PropertyWrite
      const price = Math.round(Number(draft.price));
      const bedrooms = draft.bedrooms == null || draft.bedrooms === "" ? null : Number(draft.bedrooms);
      const area = Number(Number(draft.area).toFixed(2));
      const floor = draft.property_type === "HOUSE" || draft.floor == null || draft.floor === "" ? null : Number(draft.floor);

      if (price < 100_000_000 || price > 100_000_000_000) {
        throw new Error("Giá bất động sản phải từ 100 triệu đến 100 tỷ VNĐ.");
      }
      if (bedrooms !== null && (!Number.isInteger(bedrooms) || bedrooms < 0 || bedrooms > 30)) {
        throw new Error("Số phòng ngủ phải từ 0 đến 30 hoặc để trống.");
      }
      if (area < 10 || area > 1000) {
        throw new Error("Diện tích phải từ 10 đến 1000 m².");
      }
      if (floor !== null && (!Number.isInteger(floor) || floor < 0 || floor > 80)) {
        throw new Error("Tầng phải từ 0 đến 80 hoặc để trống.");
      }

      // Check media alt attributes if media is a list
      if (Array.isArray(draft.media)) {
        for (let i = 0; i < draft.media.length; i++) {
          if (!draft.media[i].alt || !draft.media[i].alt.trim()) {
            throw new Error(`Ảnh số ${i + 1} phải có mô tả alt.`);
          }
        }
      }

      const cleanedDraft = {
        ...draft,
        price,
        bedrooms,
        area,
        floor,
        project_id: draft.project_id || null,
        storeys: draft.property_type === "HOUSE" && draft.storeys !== "" && draft.storeys != null ? Number(draft.storeys) : null,
        balcony: draft.property_type === "HOUSE" ? null : (draft.balcony || null),
        view: draft.view ? draft.view : null,
      };

      const payload = writePayload("properties", cleanedDraft);
      await staffApi.save("properties", payload, isNew);
      handleCloseEditor();
      await loadUnits();
    } catch (err) {
      if (err.status === 409) {
        setIsConflict(true);
      }
      setFormError(err.message || "Lỗi lưu bất động sản.");
    } finally {
      setSaving(false);
    }
  };

  const handleReloadConflict = async () => {
    if (!window.confirm("Tải lại dữ liệu sẽ thay thế những thông tin chưa lưu trên biểu mẫu. Bạn có chắc chắn muốn tải lại?")) {
      return;
    }
    if (isNew) {
      setDraft({ ...propertyDefaults });
      setIsConflict(false);
      setFormError(null);
    } else {
      try {
        const freshList = await staffApi.list("properties", { q: draft.id, offset: 0 });
        const fresh = freshList.items?.find((u) => u.id === draft.id);
        if (fresh) {
          setDraft({ ...propertyDefaults, ...fresh, media: fresh.media_view || [] });
          setIsConflict(false);
          setFormError(null);
        }
      } catch (err) {
        setFormError("Không thể tải lại dữ liệu mới nhất: " + err.message);
      }
    }
  };

  const handleArchive = async (unit) => {
    const ok = window.confirm(
      `Bạn có chắc chắn muốn lưu trữ bất động sản "${unit.id}"?\n\nBất động sản này sẽ bị ẩn khỏi trang tìm kiếm công khai và mọi gợi ý hiện tại chứa bất động sản này sẽ bị hủy hiệu lực.`
    );
    if (!ok) return;

    try {
      const payload = writePayload("properties", {
        ...unit,
        archived: true,
        published: false,
      });
      await staffApi.save("properties", payload, false);
      await loadUnits();
    } catch (err) {
      alert("Lỗi khi lưu trữ bất động sản: " + err.message);
    }
  };

  const handleRestore = async (unit) => {
    try {
      const payload = writePayload("properties", {
        ...unit,
        archived: false,
        published: false,
      });
      await staffApi.save("properties", payload, false);
      await loadUnits();
    } catch (err) {
      alert("Lỗi khi khôi phục bất động sản: " + err.message);
    }
  };

  const currentProject = projectsList.find((p) => p.id === draft.project_id);

  return (
    <div>
      <div className="staff-page-header">
        <div>
          <h1 className="staff-page-title">Bất động sản</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Quản lý kho bất động sản, hình ảnh mô tả, và tình trạng giao dịch
          </p>
        </div>
        <div className="staff-page-actions">
          {isAdmin && (
            <button
              type="button"
              className="staff-btn staff-btn-primary"
              onClick={handleOpenNew}
            >
              Thêm bất động sản
            </button>
          )}
        </div>
      </div>

      <InventoryReadiness user={user} properties={properties} onVerified={()=>loadUnits()} />
      {isAdmin && <InventoryImport onImported={()=>loadUnits()} />}
      {error && (
        <div className="staff-alert staff-alert-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="staff-btn staff-btn-sm staff-btn-secondary"
            onClick={() => loadUnits()}
            style={{ marginLeft: "auto" }}
          >
            Thử lại
          </button>
        </div>
      )}

      {/* Search / Filter toolbar */}
      <div className="staff-card" style={{ padding: "16px 20px" }}>
        <form onSubmit={handleSearchSubmit} style={{ display: "flex", gap: "12px", alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ flex: "1 1 300px" }}>
            <label htmlFor="unit-search-input" className="sr-only" style={{ display: "none" }}>
              Tìm bất động sản
            </label>
            <input
              id="unit-search-input"
              type="text"
              className="staff-input"
              placeholder="Tìm bất động sản theo mã căn…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Tìm bất động sản"
            />
          </div>
          <button type="submit" className="staff-btn staff-btn-secondary">
            Tìm kiếm
          </button>
        </form>
      </div>

      {/* Inline Editor for Admin */}
      {editingUnit && isAdmin && (
        <div className="staff-card" style={{ border: "2px solid var(--staff-primary)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">
              {isNew ? "Thêm bất động sản mới" : `Chỉnh sửa bất động sản: ${draft.id}`}
            </h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={handleCloseEditor}
            >
              Hủy
            </button>
          </div>

          <div className="staff-alert staff-alert-info">
            <span>
              Lưu ý: Thay đổi thông tin bất động sản sẽ khiến các đề xuất hiện tại bị hủy hiệu lực và yêu cầu nhân viên tư vấn xem xét, thực hiện gợi ý lại.
            </span>
          </div>

          {formError && (
            <div className="staff-alert staff-alert-error" role="alert">
              <span>{formError}</span>
              {isConflict && (
                <button
                  type="button"
                  className="staff-btn staff-btn-sm staff-btn-secondary"
                  onClick={handleReloadConflict}
                  style={{ marginLeft: "auto" }}
                >
                  Tải lại dữ liệu
                </button>
              )}
            </div>
          )}

          <form onSubmit={handleSave}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "16px" }}>
              <div className="staff-form-group">
                <label htmlFor="property-type" className="staff-label">Loại bất động sản</label>
                <select id="property-type" className="staff-select" value={draft.property_type || "APARTMENT"} disabled={saving || mediaBusy}
                  onChange={(e) => setDraft({...draft, property_type:e.target.value, floor:null, storeys:null, balcony:null, entrance_direction:null})}>
                  <option value="APARTMENT">Căn hộ</option><option value="HOUSE">Nhà riêng</option>
                </select>
              </div>
              {[['title','Tiêu đề'],['address','Địa chỉ'],['legal_status','Pháp lý (chưa rõ thì để trống)']].map(([key,label]) => (
                <div className="staff-form-group" key={key}>
                  <label htmlFor={`property-${key}`} className="staff-label">{label}</label>
                  <input id={`property-${key}`} className="staff-input" value={draft[key] || ''} disabled={saving || mediaBusy} maxLength={key==='address'?1000:300}
                    onChange={(e) => setDraft({...draft,[key]:e.target.value})}/>
                </div>
              ))}
              <LocationFields city={draft.city} district={draft.district} disabled={saving || mediaBusy}
                onChange={fields => setDraft(current => ({...current, ...fields}))} />
              <div className="staff-form-group">
                <label htmlFor="unit-id" className="staff-label">
                  Mã bất động sản
                </label>
                <input
                  id="unit-id"
                  type="text"
                  required
                  disabled={!isNew || saving}
                  maxLength={32}
                  className="staff-input"
                  value={draft.id}
                  onChange={(e) => setDraft({ ...draft, id: e.target.value.toUpperCase() })}
                  placeholder="Ví dụ: VHGP-S101-12A"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-project" className="staff-label">
                  Dự án
                </label>
                {isNew ? (
                  <select
                    id="unit-project"
                    disabled={saving || mediaBusy}
                    className="staff-select"
                    value={draft.project_id || ""}
                    onChange={(e) => setDraft({ ...draft, project_id: e.target.value })}
                  >
                    <option value="">Không thuộc dự án / chưa rõ</option>
                    {projectsList
                      .filter((p) => !p.archived)
                      .map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({p.id})
                        </option>
                      ))}
                  </select>
                ) : (
                  <div style={{ padding: "8px 12px", background: "#f5f5f5", borderRadius: "6px", fontSize: "14px" }}>
                    <span>{currentProject ? currentProject.name : draft.project_id} ({draft.project_id})</span>
                    {currentProject?.archived && (
                      <span style={{ marginLeft: "8px", color: "var(--staff-error)", fontSize: "12px" }}>
                        (Dự án đang lưu trữ)
                      </span>
                    )}
                  </div>
                )}
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-price" className="staff-label">
                  Giá (VND)
                </label>
                <input
                  id="unit-price"
                  type="text"
                  inputMode="numeric"
                  required
                  disabled={saving || mediaBusy}
                  className="staff-input"
                  placeholder="Ví dụ: 1,000,000,000"
                  value={draft.price === "" ? "" : String(draft.price).replace(/\B(?=(\d{3})+(?!\d))/g, ",")}
                  onChange={event => {
                    // A pasted decimal amount is truncated at the decimal point, never concatenated.
                    const integer = event.target.value.replace(/,/g, "").split(".")[0].replace(/[^0-9]/g, "");
                    setDraft({...draft, price: integer});
                  }}
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-bedrooms" className="staff-label">
                  Phòng ngủ
                </label>
                <input
                  id="unit-bedrooms"
                  type="number"
                  placeholder="Chưa rõ"
                  min={0}
                  max={30}
                  disabled={saving || mediaBusy}
                  className="staff-input"
                  value={draft.bedrooms ?? ""}
                  onChange={(e) => setDraft({ ...draft, bedrooms: e.target.value })}
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-area" className="staff-label">
                  Diện tích (m²)
                </label>
                <input
                  id="unit-area"
                  type="number"
                  required
                  min={10}
                  max={1000}
                  step="0.01"
                  disabled={saving || mediaBusy}
                  className="staff-input"
                  value={draft.area}
                  onChange={(e) => setDraft({ ...draft, area: e.target.value })}
                  onBlur={() => {
                    if (draft.area && !isNaN(draft.area)) {
                      setDraft({ ...draft, area: Number(draft.area).toFixed(2) });
                    }
                  }}
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-floor" className="staff-label">
                  {draft.property_type === "HOUSE" ? "Số tầng của nhà" : "Tầng căn hộ"}
                </label>
                <input
                  id="unit-floor"
                  type="number"
                  min={draft.property_type === "HOUSE" ? 1 : 0}
                  max={80}
                  disabled={saving || mediaBusy}
                  className="staff-input"
                  value={(draft.property_type === "HOUSE" ? draft.storeys : draft.floor) ?? ""}
                  onChange={(e) => setDraft({ ...draft, [draft.property_type === "HOUSE" ? "storeys" : "floor"]: e.target.value || null })}
                  placeholder="Chưa xác định"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-balcony" className="staff-label">
                  {draft.property_type === "HOUSE" ? "Hướng cửa" : "Hướng ban công"}
                </label>
                <select
                  id="unit-balcony"
                  disabled={saving || mediaBusy}
                  className="staff-select"
                  value={(draft.property_type === "HOUSE" ? draft.entrance_direction : draft.balcony) || ""}
                  onChange={(e) => setDraft({ ...draft, [draft.property_type === "HOUSE" ? "entrance_direction" : "balcony"]: e.target.value || null })}
                >
                  <option value="">Không xác định</option>
                  <option value="E">Đông (E)</option>
                  <option value="W">Tây (W)</option>
                  <option value="S">Nam (S)</option>
                  <option value="N">Bắc (N)</option>
                  <option value="SE">Đông Nam (SE)</option>
                  <option value="NE">Đông Bắc (NE)</option>
                  <option value="SW">Tây Nam (SW)</option>
                  <option value="NW">Tây Bắc (NW)</option>
                </select>
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-view" className="staff-label">
                  Tầm nhìn
                </label>
                <input
                  id="unit-view"
                  type="text"
                  maxLength={64}
                  disabled={saving || mediaBusy}
                  className="staff-input"
                  value={draft.view || ""}
                  onChange={(e) => setDraft({ ...draft, view: e.target.value || null })}
                  placeholder="Ví dụ: View công viên, sông"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="unit-availability" className="staff-label">
                  Tình trạng
                </label>
                <select
                  id="unit-availability"
                  required
                  disabled={saving || mediaBusy}
                  className="staff-select"
                  value={draft.availability}
                  onChange={(e) => setDraft({ ...draft, availability: e.target.value })}
                >
                  <option value="UNKNOWN">Chưa xác minh</option>
                  <option value="AVAILABLE">Còn trống</option>
                  <option value="HELD">Đang giữ chỗ</option>
                  <option value="SOLD">Đã bán</option>
                </select>
              </div>
            </div>

            <div className="staff-form-group" style={{ marginTop: "12px" }}>
              <label htmlFor="unit-description" className="staff-label">Mô tả bất động sản</label>
              <textarea id="unit-description" className="staff-input" rows={8} maxLength={4000}
                disabled={saving || mediaBusy} value={draft.description || ""}
                aria-describedby="unit-description-hint"
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                placeholder="Mô tả tự do về căn nhà, tiện ích, môi trường xung quanh và các điểm đáng chú ý." />
              <p id="unit-description-hint">Thông tin trong mô tả được dùng để tìm kiếm theo nhu cầu. Các thông tin chưa kiểm tra cần được xác minh trước khi tư vấn.</p>
              <small>{(draft.description || "").length}/4000 ký tự</small>
            </div>

            {/* Tiện ích (Amenities) */}
            <details className="staff-form-group" style={{ marginTop: "12px" }}>
              <summary className="staff-label">Tiện ích đã xác nhận (tùy chọn)</summary>
              <p>Chỉ đánh dấu tiện ích đã kiểm tra. Không chọn nghĩa là chưa ghi nhận, không khẳng định bất động sản không có tiện ích.</p>
              {amenityMentions(draft.description || "").length > 0 && <p>
                Mô tả có nhắc đến: {amenityMentions(draft.description || "").join(", ")}.
                Hãy kiểm tra ngữ cảnh trước khi xác nhận; gần một tiện ích không có nghĩa tiện ích thuộc bất động sản.
              </p>}
              <div style={{ display: "flex", flexWrap: "wrap", gap: "20px", marginTop: "4px" }}>
                {[
                  { id: "pool", label: "Hồ bơi" },
                  { id: "park", label: "Công viên" },
                  { id: "school", label: "Trường học" },
                  { id: "gym", label: "Gym" },
                  { id: "supermarket", label: "Siêu thị" },
                  { id: "parking", label: "Chỗ đậu xe" },
                  { id: "playground", label: "Khu vui chơi trẻ em" },
                ].map((item) => {
                  const checked = Array.isArray(draft.amenities) && draft.amenities.includes(item.id);
                  return (
                    <label key={item.id} style={{ display: "flex", alignItems: "center", gap: "6px", cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={saving || mediaBusy}
                        onChange={(e) => {
                          const list = Array.isArray(draft.amenities) ? [...draft.amenities] : [];
                          if (e.target.checked) {
                            list.push(item.id);
                          } else {
                            const idx = list.indexOf(item.id);
                            if (idx >= 0) list.splice(idx, 1);
                          }
                          setDraft({ ...draft, amenities: list });
                        }}
                        style={{ width: "18px", height: "18px" }}
                      />
                      <span>{item.label}</span>
                    </label>
                  );
                })}
              </div>
            </details>

            <MediaEditor key={isNew ? "new-unit" : draft.id} value={draft.media} label="Ảnh bất động sản"
              disabled={saving} onBusyChange={setMediaBusy} migrationRequired={draft.media_migration_required}
              onChange={(media) => setDraft((current) => ({ ...current, media }))} />

            <div className="staff-form-group" style={{ flexDirection: "row", alignItems: "center", gap: "10px", marginTop: "16px" }}>
              <input
                id="unit-published"
                type="checkbox"
                disabled={saving || draft.archived}
                checked={draft.published}
                onChange={(e) => setDraft({ ...draft, published: e.target.checked })}
                style={{ width: "20px", height: "20px" }}
              />
              <label htmlFor="unit-published" className="staff-label" style={{ cursor: "pointer" }}>
                Công khai
              </label>
              {draft.archived && (
                <span style={{ fontSize: "12px", color: "var(--staff-error)" }}>
                  (Bất động sản đang lưu trữ không thể công khai)
                </span>
              )}
            </div>

            <div style={{ display: "flex", gap: "12px", marginTop: "24px" }}>
              <button
                type="submit"
                disabled={saving || mediaBusy || draft.media_migration_required}
                className="staff-btn staff-btn-primary"
              >
                {saving ? "Đang lưu…" : "Lưu bất động sản"}
              </button>
              <button
                type="button"
                disabled={saving || mediaBusy}
                className="staff-btn staff-btn-secondary"
                onClick={handleCloseEditor}
              >
                Hủy
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Sale Read-only Detail Modal/Card */}
      {viewingUnit && !isAdmin && (
        <div className="staff-card" style={{ border: "1px solid var(--staff-primary)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">Chi tiết bất động sản: {viewingUnit.id}</h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={() => setViewingUnit(null)}
            >
              Đóng
            </button>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "16px" }}>
            <div>
              <strong>Mã bất động sản:</strong> {viewingUnit.id}
            </div>
            <div>
              <strong>Dự án:</strong> {viewingUnit.project_id}
            </div>
            <div>
              <strong>Giá niêm yết:</strong> {money(viewingUnit.price)}
            </div>
            <div>
              <strong>Phòng ngủ:</strong> {viewingUnit.bedrooms ?? "Chưa rõ"}
            </div>
            <div>
              <strong>Diện tích:</strong> {viewingUnit.area != null ? Number(viewingUnit.area).toFixed(1) : ""} m²
            </div>
            <div>
              <strong>{viewingUnit.property_type === "HOUSE" ? "Số tầng nhà:" : "Tầng:"}</strong> {(viewingUnit.property_type === "HOUSE" ? viewingUnit.storeys : viewingUnit.floor) ?? "Chưa xác định"}
            </div>
            <div>
              <strong>{draft.property_type === "HOUSE" ? "Hướng cửa" : "Hướng ban công"}:</strong> {viewingUnit.balcony || "Chưa xác định"}
            </div>
            <div>
              <strong>Tầm nhìn:</strong> {viewingUnit.view || "Chưa xác định"}
            </div>
            <div>
              <strong>Tình trạng:</strong> {viewingUnit.availability}
            </div>
            <div>
              <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}><strong>Mô tả:</strong> {viewingUnit.description || "Chưa có mô tả."}</p>
              <strong>Tiện ích đã xác nhận:</strong> {viewingUnit.amenities?.join(", ") || "Chưa ghi nhận"}
            </div>
            <div>
              <strong>Công khai:</strong> {viewingUnit.published ? "Có" : "Không"}
            </div>
            <div>
              <strong>Lưu trữ:</strong> {viewingUnit.archived ? "Đã lưu trữ" : "Hoạt động"}
            </div>
          </div>

          <div style={{ marginTop: "20px" }}>
            <strong>Hình ảnh bất động sản:</strong>
            {!viewingUnit.media_view?.length ? <p>Chưa có ảnh.</p> : (
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 8 }}>
                {viewingUnit.media_view.map((photo) => <MediaImage key={photo.asset_id} photo={photo} variant="thumbnail" style={{ width: 120, height: 80, objectFit: "cover" }} />)}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Units Table */}
      <div className="staff-table-container">
        <table className="staff-table">
          <thead>
            <tr>
              <th>Mã</th>
              <th>Dự án</th>
              <th>Giá</th>
              <th>Phòng ngủ</th>
              <th>Diện tích</th>
              <th>Tình trạng</th>
              <th>Công khai</th>
              <th>Lưu trữ</th>
              <th>Thao tác</th>
            </tr>
          </thead>
          <tbody>
            {loading && properties.length === 0 ? (
              <tr>
                <td colSpan={9} style={{ textAlign: "center", padding: "32px" }}>
                  Đang tải danh sách bất động sản…
                </td>
              </tr>
            ) : properties.length === 0 ? (
              <tr>
                <td colSpan={9} style={{ textAlign: "center", padding: "32px", color: "var(--staff-text-muted)" }}>
                  Không tìm thấy bất động sản nào.
                </td>
              </tr>
            ) : (
              properties.map((u) => {
                let badgeClass = "staff-badge-neutral";
                let statusLabel = u.availability;
                if (u.availability === "AVAILABLE") {
                  badgeClass = "staff-badge-emerald";
                  statusLabel = "Còn trống";
                } else if (u.availability === "HELD") {
                  badgeClass = "staff-badge-gold";
                  statusLabel = "Đang giữ chỗ";
                } else if (u.availability === "SOLD") {
                  badgeClass = "staff-badge-danger";
                  statusLabel = "Đã bán";
                }

                return (
                  <tr key={u.id}>
                    <td>
                      <strong>{u.id}</strong>
                    </td>
                    <td>{u.title || u.project_id || "Chưa rõ"}</td>
                    <td>{money(u.price)}</td>
                    <td>{u.bedrooms == null ? "Chưa rõ" : `${u.bedrooms} PN`}</td>
                    <td>{u.area != null ? Number(u.area).toFixed(1) : ""} m²</td>
                    <td>
                      <span className={`staff-badge ${badgeClass}`}>{statusLabel}</span>
                    </td>
                    <td>
                      {u.published ? (
                        <span className="staff-badge staff-badge-emerald">Công khai</span>
                      ) : (
                        <span className="staff-badge staff-badge-neutral">Riêng tư</span>
                      )}
                    </td>
                    <td>
                      {u.archived ? (
                        <span className="staff-badge staff-badge-danger">Đã lưu trữ</span>
                      ) : (
                        <span className="staff-badge staff-badge-neutral">Hoạt động</span>
                      )}
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: "6px" }}>
                        {isAdmin ? (
                          <>
                            <button
                              type="button"
                              className="staff-btn staff-btn-sm staff-btn-secondary"
                              onClick={(e) => handleOpenEdit(u, e)}
                            >
                              Sửa
                            </button>
                            {u.archived ? (
                              <button
                                type="button"
                                className="staff-btn staff-btn-sm staff-btn-secondary"
                                onClick={() => handleRestore(u)}
                              >
                                Khôi phục
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="staff-btn staff-btn-sm staff-btn-danger"
                                onClick={() => handleArchive(u)}
                              >
                                Lưu trữ
                              </button>
                            )}
                          </>
                        ) : (
                          <button
                            type="button"
                            className="staff-btn staff-btn-sm staff-btn-secondary"
                            onClick={() => setViewingUnit(u)}
                          >
                            Chi tiết
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className="staff-pagination">
        <span className="staff-pagination-info">
          Hiển thị {properties.length} / tổng số {total} bất động sản
        </span>
        <div className="staff-pagination-actions">
          <button
            type="button"
            className="staff-btn staff-btn-secondary staff-btn-sm"
            disabled={offset === 0 || loading}
            onClick={() => setOffset(Math.max(0, offset - 50))}
          >
            Trước
          </button>
          <button
            type="button"
            className="staff-btn staff-btn-secondary staff-btn-sm"
            disabled={nextOffset === null || loading}
            onClick={() => setOffset(nextOffset)}
          >
            Tiếp
          </button>
        </div>
      </div>
    </div>
  );
}
