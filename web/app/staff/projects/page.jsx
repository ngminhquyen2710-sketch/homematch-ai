"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import MediaEditor from "../../../components/MediaEditor";
import { useStaff } from "../../../components/StaffShell";
import { staffApi, projectDefaults, writePayload } from "../../../lib/staff";

export default function StaffProjectsPage() {
  const { user } = useStaff();
  const isAdmin = user?.role === "ADMIN";

  const [projects, setProjects] = useState([]);
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(null);
  const [offset, setOffset] = useState(0);
  const [searchQuery, setSearchQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Editor modal/inline state
  const [editingProject, setEditingProject] = useState(null);
  const [isNew, setIsNew] = useState(false);
  const [draft, setDraft] = useState({ ...projectDefaults });
  const [saving, setSaving] = useState(false);
  const [mediaBusy, setMediaBusy] = useState(false);
  const [formError, setFormError] = useState(null);
  const [isConflict, setIsConflict] = useState(false);

  // Read-only detail for Sale
  const [viewingProject, setViewingProject] = useState(null);

  const openerRef = useRef(null);

  const listGeneration = useRef(0);
  useEffect(() => () => { ++listGeneration.current; }, []);

  const loadProjects = useCallback(async (q = appliedQuery, off = offset) => {
    const generation = ++listGeneration.current;
    setLoading(true);
    setError(null);
    try {
      const res = await staffApi.list("projects", { q, offset: off });
      if (generation !== listGeneration.current) return;
      setProjects(res.items || []);
      setTotal(res.total || 0);
      setNextOffset(res.next_offset);
    } catch (err) {
      if (generation !== listGeneration.current) return;
      if ([401,403].includes(err.status)) { setProjects([]); setNextOffset(null); }
      setError(err.message || "Không thể tải danh sách dự án.");
    } finally {
      if (generation === listGeneration.current) setLoading(false);
    }
  }, [appliedQuery, offset]);

  useEffect(() => {
    loadProjects(appliedQuery, offset);
  }, [loadProjects, appliedQuery, offset]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setOffset(0);
    setAppliedQuery(searchQuery);
  };

  const handleOpenNew = (e) => {
    openerRef.current = e.currentTarget;
    setIsNew(true);
    setDraft({ ...projectDefaults, published: false, archived: false });
    setFormError(null);
    setIsConflict(false);
    setEditingProject(true);
  };

  const handleOpenEdit = (p, e) => {
    openerRef.current = e.currentTarget;
    setIsNew(false);
    setDraft({ ...projectDefaults, ...p, cover: p.media_view?.[0] || p.cover });
    setFormError(null);
    setIsConflict(false);
    setEditingProject(p);
  };

  const handleCloseEditor = () => {
    setEditingProject(null);
    setMediaBusy(false);
    setIsNew(false);
    setFormError(null);
    setIsConflict(false);
    if (openerRef.current) {
      openerRef.current.focus();
    }
  };

  const handleSave = async (e) => {
    e.preventDefault();
    if (saving || mediaBusy) return;

    setSaving(true);
    setFormError(null);
    setIsConflict(false);

    try {
      const payload = writePayload("projects", draft);
      await staffApi.save("projects", payload, isNew);
      handleCloseEditor();
      await loadProjects();
    } catch (err) {
      if (err.status === 409) {
        setIsConflict(true);
      }
      setFormError(err.message || "Lỗi lưu dự án.");
    } finally {
      setSaving(false);
    }
  };

  const handleReloadConflict = async () => {
    if (!window.confirm("Tải lại dữ liệu sẽ thay thế những thông tin chưa lưu trên biểu mẫu. Bạn có chắc chắn muốn tải lại?")) {
      return;
    }
    if (isNew) {
      setDraft({ ...projectDefaults });
      setIsConflict(false);
      setFormError(null);
    } else {
      try {
        const freshList = await staffApi.list("projects", { q: draft.id, offset: 0 });
        const fresh = freshList.items?.find((p) => p.id === draft.id);
        if (fresh) {
          setDraft({ ...projectDefaults, ...fresh, cover: fresh.media_view?.[0] || fresh.cover });
          setIsConflict(false);
          setFormError(null);
        }
      } catch (err) {
        setFormError("Không thể tải lại dữ liệu mới nhất: " + err.message);
      }
    }
  };

  const handleArchive = async (project) => {
    const ok = window.confirm(
      `Bạn có chắc chắn muốn lưu trữ dự án "${project.name}" (${project.id})?\n\nTất cả các căn hộ thuộc dự án này sẽ tự động ẩn khỏi trang web công khai và không còn xuất hiện trong kết quả gợi ý.`
    );
    if (!ok) return;

    try {
      const payload = writePayload("projects", {
        ...project,
        archived: true,
        published: false,
      });
      await staffApi.save("projects", payload, false);
      await loadProjects();
    } catch (err) {
      alert("Lỗi khi lưu trữ dự án: " + err.message);
    }
  };

  const handleRestore = async (project) => {
    try {
      const payload = writePayload("projects", {
        ...project,
        archived: false,
        published: false,
      });
      await staffApi.save("projects", payload, false);
      await loadProjects();
    } catch (err) {
      alert("Lỗi khi khôi phục dự án: " + err.message);
    }
  };

  return (
    <div>
      <div className="staff-page-header">
        <div>
          <h1 className="staff-page-title">Dự án</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Quản lý thông tin dự án bất động sản và trạng thái hiển thị
          </p>
        </div>
        <div className="staff-page-actions">
          {isAdmin && (
            <button
              type="button"
              className="staff-btn staff-btn-primary"
              onClick={handleOpenNew}
            >
              Thêm dự án
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="staff-alert staff-alert-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="staff-btn staff-btn-sm staff-btn-secondary"
            onClick={() => loadProjects()}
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
            <label htmlFor="project-search-input" className="sr-only" style={{ display: "none" }}>
              Tìm dự án
            </label>
            <input
              id="project-search-input"
              type="text"
              className="staff-input"
              placeholder="Tìm dự án theo mã hoặc tên…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Tìm dự án"
            />
          </div>
          <button type="submit" className="staff-btn staff-btn-secondary">
            Tìm kiếm
          </button>
        </form>
      </div>

      {/* Inline Editor for Admin */}
      {editingProject && isAdmin && (
        <div className="staff-card" style={{ border: "2px solid var(--staff-primary)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">
              {isNew ? "Thêm dự án mới" : `Chỉnh sửa dự án: ${draft.name} (${draft.id})`}
            </h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={handleCloseEditor}
            >
              Hủy
            </button>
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
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "16px" }}>
              <div className="staff-form-group">
                <label htmlFor="proj-id" className="staff-label">
                  Mã dự án
                </label>
                <input
                  id="proj-id"
                  type="text"
                  required
                  disabled={!isNew || saving}
                  maxLength={32}
                  className="staff-input"
                  value={draft.id}
                  onChange={(e) => setDraft({ ...draft, id: e.target.value.toUpperCase() })}
                  placeholder="Ví dụ: VHGP"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="proj-name" className="staff-label">
                  Tên dự án
                </label>
                <input
                  id="proj-name"
                  type="text"
                  required
                  disabled={saving || mediaBusy}
                  maxLength={128}
                  className="staff-input"
                  value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  placeholder="Ví dụ: Vinhomes Grand Park"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="proj-district" className="staff-label">
                  Quận / khu vực
                </label>
                <input
                  id="proj-district"
                  type="text"
                  required
                  disabled={saving || mediaBusy}
                  maxLength={64}
                  className="staff-input"
                  value={draft.district}
                  onChange={(e) => setDraft({ ...draft, district: e.target.value })}
                  placeholder="Ví dụ: TP. Thủ Đức"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="proj-developer" className="staff-label">
                  Chủ đầu tư
                </label>
                <input
                  id="proj-developer"
                  type="text"
                  required
                  disabled={saving || mediaBusy}
                  maxLength={128}
                  className="staff-input"
                  value={draft.developer}
                  onChange={(e) => setDraft({ ...draft, developer: e.target.value })}
                  placeholder="Ví dụ: Vingroup"
                />
              </div>
            </div>

            <div className="staff-form-group">
              <label htmlFor="proj-legal" className="staff-label">
                Thông tin pháp lý
              </label>
              <input
                id="proj-legal"
                type="text"
                required
                disabled={saving || mediaBusy}
                maxLength={256}
                className="staff-input"
                value={draft.legal_status}
                onChange={(e) => setDraft({ ...draft, legal_status: e.target.value })}
                placeholder="Ví dụ: Sổ hồng sở hữu lâu dài"
              />
            </div>

            <div className="staff-form-group">
              <label htmlFor="proj-desc" className="staff-label">
                Mô tả
              </label>
              <textarea
                id="proj-desc"
                required
                disabled={saving || mediaBusy}
                maxLength={2000}
                className="staff-textarea"
                value={draft.description}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                placeholder="Mô tả tổng quan về dự án…"
              />
            </div>

            <MediaEditor key={isNew ? "new-project" : draft.id} value={draft.cover ? [draft.cover] : []} max={1} label="Ảnh bìa dự án"
              disabled={saving} onBusyChange={setMediaBusy}
              onChange={(photos) => setDraft((current) => ({ ...current, cover: photos[0] || null }))} />

            <div className="staff-form-group" style={{ flexDirection: "row", alignItems: "center", gap: "10px" }}>
              <input
                id="proj-published"
                type="checkbox"
                disabled={saving || draft.archived}
                checked={draft.published}
                onChange={(e) => setDraft({ ...draft, published: e.target.checked })}
                style={{ width: "20px", height: "20px" }}
              />
              <label htmlFor="proj-published" className="staff-label" style={{ cursor: "pointer" }}>
                Công khai
              </label>
              {draft.archived && (
                <span style={{ fontSize: "12px", color: "var(--staff-error)" }}>
                  (Dự án đang lưu trữ không thể công khai)
                </span>
              )}
            </div>

            <div style={{ display: "flex", gap: "12px", marginTop: "24px" }}>
              <button
                type="submit"
                disabled={saving || mediaBusy}
                className="staff-btn staff-btn-primary"
              >
                {saving ? "Đang lưu…" : "Lưu dự án"}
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
      {viewingProject && !isAdmin && (
        <div className="staff-card" style={{ border: "1px solid var(--staff-primary)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">Chi tiết dự án: {viewingProject.name}</h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={() => setViewingProject(null)}
            >
              Đóng
            </button>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "16px" }}>
            <div>
              <strong>Mã dự án:</strong> {viewingProject.id}
            </div>
            <div>
              <strong>Quận / khu vực:</strong> {viewingProject.district}
            </div>
            <div>
              <strong>Chủ đầu tư:</strong> {viewingProject.developer}
            </div>
            <div>
              <strong>Pháp lý:</strong> {viewingProject.legal_status}
            </div>
            <div>
              <strong>Công khai:</strong> {viewingProject.published ? "Có" : "Không"}
            </div>
            <div>
              <strong>Lưu trữ:</strong> {viewingProject.archived ? "Đã lưu trữ" : "Đang hoạt động"}
            </div>
          </div>
          <div style={{ marginTop: "16px" }}>
            <strong>Mô tả:</strong>
            <p style={{ marginTop: "4px", color: "var(--staff-text-muted)" }}>{viewingProject.description}</p>
          </div>
        </div>
      )}

      {/* Projects Table */}
      <div className="staff-table-container">
        <table className="staff-table">
          <thead>
            <tr>
              <th>Mã</th>
              <th>Tên dự án</th>
              <th>Khu vực</th>
              <th>Công khai</th>
              <th>Lưu trữ</th>
              <th>Phiên bản</th>
              <th>Thao tác</th>
            </tr>
          </thead>
          <tbody>
            {loading && projects.length === 0 ? (
              <tr>
                <td colSpan={7} style={{ textAlign: "center", padding: "32px" }}>
                  Đang tải danh sách dự án…
                </td>
              </tr>
            ) : projects.length === 0 ? (
              <tr>
                <td colSpan={7} style={{ textAlign: "center", padding: "32px", color: "var(--staff-text-muted)" }}>
                  Không tìm thấy dự án nào.
                </td>
              </tr>
            ) : (
              projects.map((p) => (
                <tr key={p.id}>
                  <td>
                    <strong>{p.id}</strong>
                  </td>
                  <td>{p.name}</td>
                  <td>{p.district}</td>
                  <td>
                    {p.published ? (
                      <span className="staff-badge staff-badge-emerald">Công khai</span>
                    ) : (
                      <span className="staff-badge staff-badge-neutral">Riêng tư</span>
                    )}
                  </td>
                  <td>
                    {p.archived ? (
                      <span className="staff-badge staff-badge-danger">Đã lưu trữ</span>
                    ) : (
                      <span className="staff-badge staff-badge-neutral">Hoạt động</span>
                    )}
                  </td>
                  <td>{p.version}</td>
                  <td>
                    <div style={{ display: "flex", gap: "6px" }}>
                      {isAdmin ? (
                        <>
                          <button
                            type="button"
                            className="staff-btn staff-btn-sm staff-btn-secondary"
                            onClick={(e) => handleOpenEdit(p, e)}
                          >
                            Sửa
                          </button>
                          {p.archived ? (
                            <button
                              type="button"
                              className="staff-btn staff-btn-sm staff-btn-secondary"
                              onClick={() => handleRestore(p)}
                            >
                              Khôi phục
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="staff-btn staff-btn-sm staff-btn-danger"
                              onClick={() => handleArchive(p)}
                            >
                              Lưu trữ
                            </button>
                          )}
                        </>
                      ) : (
                        <button
                          type="button"
                          className="staff-btn staff-btn-sm staff-btn-secondary"
                          onClick={() => setViewingProject(p)}
                        >
                          Chi tiết
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className="staff-pagination">
        <span className="staff-pagination-info">
          Hiển thị {projects.length} / tổng số {total} dự án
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
