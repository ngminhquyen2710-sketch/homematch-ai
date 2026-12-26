"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { useStaff } from "../../../components/StaffShell";
import { staffApi } from "../../../lib/staff";

export default function StaffConsultationsPage() {
  const { user } = useStaff();
  const isAdmin = user?.role === "ADMIN";

  const [conversations, setConversations] = useState([]);
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(null);
  const [offset, setOffset] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Sales accounts list for assignment dropdown
  const [salesStaff, setSalesStaff] = useState([]);

  // Selected conversation detail
  const [selectedId, setSelectedId] = useState(null);
  const selectedRef = useRef(null);
  const detailGeneration = useRef(0);
  const listGeneration = useRef(0);
  useEffect(() => () => { ++listGeneration.current; ++detailGeneration.current; }, []);
  const [conversationDetail, setConversationDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState(null);

  // Assignment & Close state
  const [selectedSaleId, setSelectedSaleId] = useState("");
  const [savingAssign, setSavingAssign] = useState(false);
  const [closing, setClosing] = useState(false);
  const [actionError, setActionError] = useState(null);

  // Fetch sales staff list
  useEffect(() => {
    if (!isAdmin) return;
    async function fetchSales() {
      try {
        let off = 0;
        const allSales = [];
        do {
          const res = await staffApi.list("accounts", { offset: off });
          const items = res.items || [];
          allSales.push(
            ...items.filter((a) => a.role === "SALE" && a.active === true)
          );
          off = res.next_offset;
        } while (off !== null);
        setSalesStaff(allSales);
      } catch {
        // Ignore fallback
      }
    }
    fetchSales();
  }, [isAdmin]);

  // Load conversations list
  const loadConversations = useCallback(
    async (q = appliedQuery, stat = statusFilter, off = offset) => {
      if (!isAdmin) return;
      const generation=++listGeneration.current;
      setLoading(true);
      setError(null);
      try {
        const res = await staffApi.list("conversations", {
          q,
          status: stat,
          offset: off,
        });
        if(generation!==listGeneration.current)return;
        setConversations(res.items || []);
        setTotal(res.total || 0);
        setNextOffset(res.next_offset);
      } catch (err) {
        if(generation!==listGeneration.current)return;
        if([401,403].includes(err.status))setConversations([]);
        setError(err.message || "Không thể tải danh sách cuộc tư vấn.");
      } finally {
        if(generation===listGeneration.current)setLoading(false);
      }
    },
    [isAdmin, appliedQuery, statusFilter, offset]
  );

  useEffect(() => {
    if (isAdmin) {
      loadConversations(appliedQuery, statusFilter, offset);
    }
  }, [isAdmin, loadConversations, appliedQuery, statusFilter, offset]);

  // Load single conversation detail
  const loadDetail = useCallback(async (id) => {
    const generation = ++detailGeneration.current;
    setConversationDetail(null); setLoadingDetail(true);
    setDetailError(null);
    setActionError(null);
    try {
      const res = await staffApi.conversation(id);
      if(generation !== detailGeneration.current)return;
      setConversationDetail(res.conversation || res);
      const assignedSaleId = res.conversation?.assigned_sale ?? res.conversation?.assigned_sale_id ?? res.assigned_sale ?? res.assigned_sale_id;
      setSelectedSaleId(assignedSaleId == null ? "" : String(assignedSaleId));
    } catch (err) {
      if(generation !== detailGeneration.current)return;
      setDetailError(err.message || "Không thể tải chi tiết cuộc tư vấn.");
    } finally {
      if(generation === detailGeneration.current)setLoadingDetail(false);
    }
  }, []);

  // Poll conversation metadata every 5 seconds while visible
  useEffect(() => {
    if (!selectedId || !isAdmin) return;

    let active = true;
    const interval = setInterval(async () => {
      if (typeof document !== "undefined" && !document.hidden) {
        try {
          const res = await staffApi.conversation(selectedId);
          if(!active || selectedRef.current !== selectedId)return;
          setConversationDetail((prev) => ({
            ...prev,
            ...(res.conversation || res),
          }));
        } catch {
          // Ignore background polling error
        }
      }
    }, 5000);

    return () => { active = false; clearInterval(interval); };
  }, [selectedId, isAdmin]);

  const handleSelectConversation = (id) => {
    selectedRef.current = id;
    setSelectedId(id);
    loadDetail(id);
  };

  const handleAssign = async (e) => {
    e.preventDefault();
    if (savingAssign || !conversationDetail) return;

    setSavingAssign(true);
    setActionError(null);

    const saleIdPayload = selectedSaleId ? selectedSaleId : null;

    try {
      await staffApi.assign(conversationDetail.id, conversationDetail.version, saleIdPayload);
      if(selectedRef.current!==conversationDetail.id)return;
      await loadDetail(conversationDetail.id);
      await loadConversations();
    } catch (err) {
      if(selectedRef.current!==conversationDetail.id)return;
      setActionError(err.message || "Không thể phân công cuộc tư vấn.");
      if (err.status === 409) {
        // Refetch to see current version and owner
        loadDetail(conversationDetail.id);
      }
    } finally {
      setSavingAssign(false);
    }
  };

  const handleClose = async () => {
    if (closing || !conversationDetail) return;

    const ok = window.confirm(
      `Bạn có chắc chắn muốn đóng cuộc tư vấn "${conversationDetail.id}"?\n\nSau khi đóng, cuộc tư vấn sẽ kết thúc và không thể mở lại.`
    );
    if (!ok) return;

    setClosing(true);
    setActionError(null);

    try {
      await staffApi.close(conversationDetail.id, conversationDetail.version);
      if(selectedRef.current!==conversationDetail.id)return;
      await loadDetail(conversationDetail.id);
      await loadConversations();
    } catch (err) {
      if(selectedRef.current!==conversationDetail.id)return;
      setActionError(err.message || "Không thể đóng cuộc tư vấn.");
      if (err.status === 409) {
        loadDetail(conversationDetail.id);
      }
    } finally {
      setClosing(false);
    }
  };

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

  return (
    <div>
      <div className="staff-page-header">
        <div>
          <h1 className="staff-page-title">Tư vấn</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Giám sát toàn bộ tiến trình tư vấn khách hàng, phân công và đóng phiên tư vấn
          </p>
        </div>
      </div>

      {error && (
        <div className="staff-alert staff-alert-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="staff-btn staff-btn-sm staff-btn-secondary"
            onClick={() => loadConversations()}
            style={{ marginLeft: "auto" }}
          >
            Thử lại
          </button>
        </div>
      )}

      {/* Filter and search bar */}
      <div className="staff-card" style={{ padding: "16px 20px" }}>
        <div style={{ display: "flex", gap: "12px", alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ flex: "1 1 260px" }}>
            <input
              type="text"
              className="staff-input"
              placeholder="Tìm theo mã cuộc tư vấn…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Tìm cuộc tư vấn"
            />
          </div>
          <div>
            <select
              className="staff-select"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              aria-label="Lọc theo trạng thái"
            >
              <option value="">Tất cả trạng thái</option>
              <option value="OPEN">Đang mở (OPEN)</option>
              <option value="CLOSED">Đã đóng (CLOSED)</option>
            </select>
          </div>
          <button
            type="button"
            className="staff-btn staff-btn-secondary"
            onClick={() => {
              setOffset(0);
              setAppliedQuery(searchQuery);
            }}
          >
            Tìm kiếm
          </button>
        </div>
      </div>

      {/* Layout split or table view */}
      <div style={{ display: "grid", gridTemplateColumns: selectedId ? "minmax(0, 1fr) minmax(0, 1fr)" : "minmax(0, 1fr)", gap: "20px" }}>
        {/* Left: List table */}
        <div>
          <div className="staff-table-container">
            <table className="staff-table">
              <thead>
                <tr>
                  <th>Mã tư vấn</th>
                  <th>Thời gian</th>
                  <th>Trạng thái</th>
                  <th>Chuyên viên</th>
                  <th>Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {loading && conversations.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: "center", padding: "32px" }}>
                      Đang tải danh sách tư vấn…
                    </td>
                  </tr>
                ) : conversations.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: "center", padding: "32px", color: "var(--staff-text-muted)" }}>
                      Không có cuộc tư vấn nào.
                    </td>
                  </tr>
                ) : (
                  conversations.map((c) => (
                    <tr
                      key={c.id}
                      style={{
                        backgroundColor: selectedId === c.id ? "#f0f7f4" : undefined,
                      }}
                    >
                      <td>
                        <strong>{c.id.substring(0, 8)}…</strong>
                      </td>
                      <td>{c.created_at ? new Date(c.created_at).toLocaleString("vi-VN") : "N/A"}</td>
                      <td>
                        <span
                          className={`staff-badge ${
                            c.status === "OPEN" ? "staff-badge-emerald" : "staff-badge-neutral"
                          }`}
                        >
                          {c.status === "OPEN" ? "Đang mở" : "Đã đóng"}
                        </span>
                      </td>
                      <td>{c.assigned_sale_name || <em style={{ color: "var(--staff-text-muted)" }}>Chưa phân công</em>}</td>
                      <td>
                        <button
                          type="button"
                          className="staff-btn staff-btn-sm staff-btn-secondary"
                          onClick={() => handleSelectConversation(c.id)}
                        >
                          Xem
                        </button>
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
              Hiển thị {conversations.length} / tổng {total}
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

        {/* Right: Selected Detail Inspection Panel */}
        {selectedId && (
          <div className="staff-card" style={{ display: "flex", flexDirection: "column", height: "fit-content" }}>
            <div className="staff-card-header">
              <div>
                <h2 className="staff-card-title">Chi tiết tư vấn: {selectedId.substring(0, 12)}…</h2>
                <div style={{ fontSize: "12px", color: "var(--staff-text-muted)", marginTop: "2px" }}>
                  Trạng thái: <strong>{conversationDetail?.status}</strong> | Phiên bản: {conversationDetail?.version}
                </div>
              </div>
              <button
                type="button"
                className="staff-btn staff-btn-sm staff-btn-secondary"
                onClick={() => setSelectedId(null)}
              >
                Đóng
              </button>
            </div>

            {detailError && (
              <div className="staff-alert staff-alert-error" role="alert">
                <span>{detailError}</span>
              </div>
            )}

            {actionError && (
              <div className="staff-alert staff-alert-error" role="alert">
                <span>{actionError}</span>
              </div>
            )}

            {loadingDetail ? (
              <div style={{ padding: "32px", textAlign: "center", color: "var(--staff-text-muted)" }}>
                Đang tải chi tiết cuộc tư vấn…
              </div>
            ) : conversationDetail && (
              <>
                {/* Admin Assignment & Close Controls */}
                <div style={{ padding: "12px 16px", background: "#f8f9fa", borderRadius: "6px", marginBottom: "16px" }}>
                  <form onSubmit={handleAssign} style={{ display: "flex", gap: "8px", alignItems: "flex-end", flexWrap: "wrap" }}>
                    <div style={{ flex: 1, minWidth: "180px" }}>
                      <label htmlFor="assign-sale-select" className="staff-label" style={{ fontSize: "12px" }}>
                        Chuyên viên phụ trách
                      </label>
                      <select
                        id="assign-sale-select"
                        className="staff-select"
                        disabled={conversationDetail.status === "CLOSED" || savingAssign}
                        value={selectedSaleId}
                        onChange={(e) => setSelectedSaleId(e.target.value)}
                      >
                        <option value="">Chưa phân công</option>
                        {conversationDetail.assigned_sale && !salesStaff.some((s) => String(s.id) === String(conversationDetail.assigned_sale)) && (
                          <option value={String(conversationDetail.assigned_sale)}>
                            {conversationDetail.assigned_sale_name || "Chuyên viên hiện tại (không còn hoạt động)"}
                          </option>
                        )}
                        {salesStaff.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.username}
                          </option>
                        ))}
                      </select>
                    </div>

                    {conversationDetail.status === "OPEN" && (
                      <button
                        type="submit"
                        disabled={savingAssign}
                        className="staff-btn staff-btn-primary staff-btn-sm"
                      >
                        {savingAssign ? "Đang lưu…" : "Phân công"}
                      </button>
                    )}

                    {conversationDetail.status === "OPEN" && (
                      <button
                        type="button"
                        disabled={closing}
                        className="staff-btn staff-btn-danger staff-btn-sm"
                        onClick={handleClose}
                      >
                        {closing ? "Đang đóng…" : "Đóng tư vấn"}
                      </button>
                    )}
                  </form>
                  {conversationDetail.status === "CLOSED" && (
                    <div style={{ fontSize: "12px", color: "var(--staff-text-muted)", marginTop: "6px" }}>
                      Cuộc tư vấn này đã đóng. Không thể phân công lại hoặc gửi thêm tin nhắn.
                    </div>
                  )}
                </div>

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px" }}>
                  <span className="staff-label">Biên bản cuộc trò chuyện</span>
                  <Link href={`/staff/consultations/${encodeURIComponent(selectedId)}/history`} className="staff-btn staff-btn-sm staff-btn-secondary">
                    Xem lịch sử đầy đủ
                  </Link>
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
