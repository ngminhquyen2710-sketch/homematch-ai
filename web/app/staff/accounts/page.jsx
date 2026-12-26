"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { useStaff } from "../../../components/StaffShell";
import { staffApi } from "../../../lib/staff";

export default function StaffAccountsPage() {
  const { user, refreshSession } = useStaff();
  const isAdmin = user?.role === "ADMIN";

  const [accounts, setAccounts] = useState([]);
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Create form state
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [createUsername, setCreateUsername] = useState("");
  const [createPassword, setCreatePassword] = useState("");
  const [createRole, setCreateRole] = useState("SALE");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState(null);

  // Edit account state
  const [editingAccount, setEditingAccount] = useState(null);
  const [editRole, setEditRole] = useState("SALE");
  const [editActive, setEditActive] = useState(true);
  const [savingEdit, setSavingEdit] = useState(false);
  const [editError, setEditError] = useState(null);

  // Reset password state
  const [resettingAccount, setResettingAccount] = useState(null);
  const [resetPasswordVal, setResetPasswordVal] = useState("");
  const [savingReset, setSavingReset] = useState(false);
  const [resetError, setResetError] = useState(null);

  const openerRef = useRef(null);

  const listGeneration = useRef(0);
  useEffect(() => () => { ++listGeneration.current; }, []);

  const loadAccounts = useCallback(async (off = offset) => {
    if (!isAdmin) return;
    const generation = ++listGeneration.current;
    setLoading(true);
    setError(null);
    try {
      const res = await staffApi.list("accounts", { offset: off });
      if (generation !== listGeneration.current) return;
      setAccounts(res.items || []);
      setTotal(res.total || 0);
      setNextOffset(res.next_offset);
    } catch (err) {
      if (generation !== listGeneration.current) return;
      if ([401,403].includes(err.status)) { setAccounts([]); setNextOffset(null); }
      setError(err.message || "Không thể tải danh sách tài khoản nhân viên.");
    } finally {
      if (generation === listGeneration.current) setLoading(false);
    }
  }, [isAdmin, offset]);

  useEffect(() => {
    if (isAdmin) {
      loadAccounts(offset);
    }
  }, [isAdmin, loadAccounts, offset]);

  // Defense-in-depth: if not Admin, show access denied
  if (!isAdmin) {
    return (
      <div className="staff-card" style={{ padding: "32px", textAlign: "center" }}>
        <h2 className="staff-page-title" style={{ color: "var(--staff-error)", marginBottom: "16px" }}>
          Từ chối truy cập
        </h2>
        <p style={{ fontSize: "16px", color: "var(--staff-text-muted)" }}>
          Bạn không có quyền truy cập trang này.
        </p>
      </div>
    );
  }

  const handleCreateSubmit = async (e) => {
    e.preventDefault();
    if (creating) return;

    setCreating(true);
    setCreateError(null);

    try {
      await staffApi.createAccount({
        username: createUsername.trim(),
        password: createPassword,
        role: createRole,
      });
      // Clear password in memory and reset form
      setCreatePassword("");
      setCreateUsername("");
      setCreateRole("SALE");
      setShowCreateForm(false);
      await loadAccounts();
    } catch (err) {
      setCreateError(err.message || "Không thể tạo tài khoản.");
    } finally {
      setCreating(false);
    }
  };

  const handleOpenEdit = (acc, e) => {
    openerRef.current = e.currentTarget;
    setEditingAccount(acc);
    setEditRole(acc.role);
    setEditActive(acc.active);
    setEditError(null);
  };

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (savingEdit || !editingAccount) return;

    if (!editActive && editingAccount.active) {
      const ok = window.confirm(`Bạn có chắc chắn muốn vô hiệu hóa tài khoản "${editingAccount.username}"?`);
      if (!ok) return;
    }

    setSavingEdit(true);
    setEditError(null);

    try {
      await staffApi.editAccount(editingAccount.id, {
        version: editingAccount.version,
        role: editRole,
        active: editActive,
      });
      setEditingAccount(null);
      if (editingAccount.id === user.id) {
        await refreshSession();
      }
      await loadAccounts();
    } catch (err) {
      setEditError(err.message || "Không thể cập nhật tài khoản.");
    } finally {
      setSavingEdit(false);
    }
  };

  const handleOpenReset = (acc, e) => {
    openerRef.current = e.currentTarget;
    setResettingAccount(acc);
    setResetPasswordVal("");
    setResetError(null);
  };

  const handleSaveReset = async (e) => {
    e.preventDefault();
    if (savingReset || !resettingAccount) return;

    setSavingReset(true);
    setResetError(null);

    try {
      await staffApi.resetPassword(resettingAccount.id, {
        version: resettingAccount.version,
        password: resetPasswordVal,
      });
      // Clear password immediately
      setResetPasswordVal("");
      setResettingAccount(null);
      if (resettingAccount.id === user.id) {
        await refreshSession();
      }
      await loadAccounts();
    } catch (err) {
      setResetError(err.message || "Không thể đặt lại mật khẩu.");
    } finally {
      setSavingReset(false);
    }
  };

  return (
    <div>
      <div className="staff-page-header">
        <div>
          <h1 className="staff-page-title">Nhân viên</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Quản trị tài khoản, phân quyền quản trị viên và chuyên viên tư vấn
          </p>
        </div>
        <div className="staff-page-actions">
          <button
            type="button"
            className="staff-btn staff-btn-primary"
            onClick={() => {
              setShowCreateForm(!showCreateForm);
              setCreateError(null);
            }}
          >
            {showCreateForm ? "Đóng biểu mẫu" : "Thêm nhân viên"}
          </button>
        </div>
      </div>

      {error && (
        <div className="staff-alert staff-alert-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="staff-btn staff-btn-sm staff-btn-secondary"
            onClick={() => loadAccounts()}
            style={{ marginLeft: "auto" }}
          >
            Thử lại
          </button>
        </div>
      )}

      {/* Create Account Form */}
      {showCreateForm && (
        <div className="staff-card" style={{ border: "2px solid var(--staff-primary)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">Tạo tài khoản nhân viên mới</h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={() => setShowCreateForm(false)}
            >
              Hủy
            </button>
          </div>

          {createError && (
            <div className="staff-alert staff-alert-error" role="alert">
              <span>{createError}</span>
            </div>
          )}

          <form onSubmit={handleCreateSubmit}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "16px" }}>
              <div className="staff-form-group">
                <label htmlFor="create-username" className="staff-label">
                  Tên đăng nhập
                </label>
                <input
                  id="create-username"
                  type="text"
                  required
                  minLength={3}
                  maxLength={64}
                  pattern="^[a-zA-Z0-9_.-]{3,64}$"
                  disabled={creating}
                  className="staff-input"
                  value={createUsername}
                  onChange={(e) => setCreateUsername(e.target.value)}
                  placeholder="Từ 3 đến 64 ký tự (chữ, số, _, -, .)"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="create-password" className="staff-label">
                  Mật khẩu
                </label>
                <input
                  id="create-password"
                  type="password"
                  required
                  minLength={12}
                  maxLength={200}
                  disabled={creating}
                  className="staff-input"
                  value={createPassword}
                  onChange={(e) => setCreatePassword(e.target.value)}
                  placeholder="Ít nhất 12 ký tự"
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="create-role" className="staff-label">
                  Vai trò
                </label>
                <select
                  id="create-role"
                  required
                  disabled={creating}
                  className="staff-select"
                  value={createRole}
                  onChange={(e) => setCreateRole(e.target.value)}
                >
                  <option value="SALE">SALE (Chuyên viên tư vấn)</option>
                  <option value="ADMIN">ADMIN (Quản trị viên)</option>
                </select>
              </div>
            </div>

            <div style={{ display: "flex", gap: "12px", marginTop: "20px" }}>
              <button
                type="submit"
                disabled={creating}
                className="staff-btn staff-btn-primary"
              >
                {creating ? "Đang tạo…" : "Tạo tài khoản"}
              </button>
              <button
                type="button"
                disabled={creating}
                className="staff-btn staff-btn-secondary"
                onClick={() => setShowCreateForm(false)}
              >
                Hủy
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Edit Account Modal/Card */}
      {editingAccount && (
        <div className="staff-card" style={{ border: "2px solid var(--staff-secondary)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">Chỉnh sửa tài khoản: {editingAccount.username}</h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={() => setEditingAccount(null)}
            >
              Hủy
            </button>
          </div>

          {editError && (
            <div className="staff-alert staff-alert-error" role="alert">
              <span>{editError}</span>
              {editError.includes("Tư vấn") || editError.includes("consultations") || editError.includes("chưa hoàn tất") ? (
                <Link href="/staff/consultations" className="staff-btn staff-btn-sm staff-btn-secondary" style={{ marginLeft: "auto" }}>
                  Chuyển đến Tư vấn
                </Link>
              ) : null}
            </div>
          )}

          <form onSubmit={handleSaveEdit}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "16px" }}>
              <div className="staff-form-group">
                <label htmlFor="edit-acc-username" className="staff-label">
                  Tên đăng nhập (Cố định)
                </label>
                <input
                  id="edit-acc-username"
                  type="text"
                  disabled
                  className="staff-input"
                  value={editingAccount.username}
                  style={{ background: "#f5f5f5" }}
                />
              </div>

              <div className="staff-form-group">
                <label htmlFor="edit-acc-role" className="staff-label">
                  Vai trò
                </label>
                <select
                  id="edit-acc-role"
                  required
                  disabled={savingEdit}
                  className="staff-select"
                  value={editRole}
                  onChange={(e) => setEditRole(e.target.value)}
                >
                  <option value="SALE">SALE (Chuyên viên tư vấn)</option>
                  <option value="ADMIN">ADMIN (Quản trị viên)</option>
                </select>
              </div>

              <div className="staff-form-group">
                <label htmlFor="edit-acc-active" className="staff-label">
                  Trạng thái hoạt động
                </label>
                <select
                  id="edit-acc-active"
                  required
                  disabled={savingEdit}
                  className="staff-select"
                  value={editActive ? "true" : "false"}
                  onChange={(e) => setEditActive(e.target.value === "true")}
                >
                  <option value="true">Đang hoạt động</option>
                  <option value="false">Đã vô hiệu hóa</option>
                </select>
              </div>
            </div>

            <div style={{ display: "flex", gap: "12px", marginTop: "20px" }}>
              <button
                type="submit"
                disabled={savingEdit}
                className="staff-btn staff-btn-primary"
              >
                {savingEdit ? "Đang lưu…" : "Cập nhật tài khoản"}
              </button>
              <button
                type="button"
                disabled={savingEdit}
                className="staff-btn staff-btn-secondary"
                onClick={() => setEditingAccount(null)}
              >
                Hủy
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Reset Password Modal/Card */}
      {resettingAccount && (
        <div className="staff-card" style={{ border: "2px solid var(--staff-warning)" }}>
          <div className="staff-card-header">
            <h2 className="staff-card-title">Đặt lại mật khẩu cho: {resettingAccount.username}</h2>
            <button
              type="button"
              className="staff-btn staff-btn-sm staff-btn-secondary"
              onClick={() => {
                setResettingAccount(null);
                setResetPasswordVal("");
              }}
            >
              Hủy
            </button>
          </div>

          {resetError && (
            <div className="staff-alert staff-alert-error" role="alert">
              <span>{resetError}</span>
            </div>
          )}

          <form onSubmit={handleSaveReset}>
            <div className="staff-form-group">
              <label htmlFor="reset-new-password" className="staff-label">
                Mật khẩu mới
              </label>
              <input
                id="reset-new-password"
                type="password"
                required
                minLength={12}
                maxLength={200}
                disabled={savingReset}
                className="staff-input"
                placeholder="Nhập mật khẩu mới (tối thiểu 12 ký tự)"
                value={resetPasswordVal}
                onChange={(e) => setResetPasswordVal(e.target.value)}
              />
            </div>

            <div style={{ display: "flex", gap: "12px", marginTop: "20px" }}>
              <button
                type="submit"
                disabled={savingReset}
                className="staff-btn staff-btn-primary"
              >
                {savingReset ? "Đang cập nhật…" : "Lưu mật khẩu mới"}
              </button>
              <button
                type="button"
                disabled={savingReset}
                className="staff-btn staff-btn-secondary"
                onClick={() => {
                  setResettingAccount(null);
                  setResetPasswordVal("");
                }}
              >
                Hủy
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Accounts Table */}
      <div className="staff-table-container">
        <table className="staff-table">
          <thead>
            <tr>
              <th>Tên đăng nhập</th>
              <th>Vai trò</th>
              <th>Trạng thái</th>
              <th>Phiên bản</th>
              <th>Thao tác</th>
            </tr>
          </thead>
          <tbody>
            {loading && accounts.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ textAlign: "center", padding: "32px" }}>
                  Đang tải danh sách tài khoản…
                </td>
              </tr>
            ) : accounts.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ textAlign: "center", padding: "32px", color: "var(--staff-text-muted)" }}>
                  Không có tài khoản nào.
                </td>
              </tr>
            ) : (
              accounts.map((acc) => (
                <tr key={acc.id}>
                  <td>
                    <strong>{acc.username}</strong>
                    {acc.id === user.id && (
                      <span style={{ marginLeft: "8px", fontSize: "11px", color: "var(--staff-primary)", fontWeight: "600" }}>
                        (Bạn)
                      </span>
                    )}
                  </td>
                  <td>
                    <span className={`staff-badge ${acc.role === "ADMIN" ? "staff-badge-gold" : "staff-badge-emerald"}`}>
                      {acc.role}
                    </span>
                  </td>
                  <td>
                    {acc.active ? (
                      <span className="staff-badge staff-badge-emerald">Hoạt động</span>
                    ) : (
                      <span className="staff-badge staff-badge-danger">Vô hiệu hóa</span>
                    )}
                  </td>
                  <td>{acc.version}</td>
                  <td>
                    <div style={{ display: "flex", gap: "6px" }}>
                      <button
                        type="button"
                        className="staff-btn staff-btn-sm staff-btn-secondary"
                        onClick={(e) => handleOpenEdit(acc, e)}
                      >
                        Sửa
                      </button>
                      <button
                        type="button"
                        className="staff-btn staff-btn-sm staff-btn-secondary"
                        onClick={(e) => handleOpenReset(acc, e)}
                      >
                        Đặt lại mật khẩu
                      </button>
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
          Hiển thị {accounts.length} / tổng số {total} tài khoản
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
