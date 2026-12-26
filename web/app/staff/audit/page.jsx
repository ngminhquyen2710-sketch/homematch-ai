"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import { useStaff } from "../../../components/StaffShell";
import { staffApi } from "../../../lib/staff";

export default function StaffAuditPage() {
  const { user } = useStaff();
  const isAdmin = user?.role === "ADMIN";

  const [auditLogs, setAuditLogs] = useState([]);
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const listGeneration = useRef(0);
  useEffect(() => () => { ++listGeneration.current; }, []);

  const loadAudit = useCallback(async (off = offset) => {
    if (!isAdmin) return;
    const generation = ++listGeneration.current;
    setLoading(true);
    setError(null);
    try {
      const res = await staffApi.list("audit", { offset: off });
      if (generation !== listGeneration.current) return;
      setAuditLogs(res.items || []);
      setTotal(res.total || 0);
      setNextOffset(res.next_offset);
    } catch (err) {
      if (generation !== listGeneration.current) return;
      if ([401,403].includes(err.status)) { setAuditLogs([]); setNextOffset(null); }
      setError(err.message || "Không thể tải nhật ký lịch sử hoạt động.");
    } finally {
      if (generation === listGeneration.current) setLoading(false);
    }
  }, [isAdmin, offset]);

  useEffect(() => {
    if (isAdmin) {
      loadAudit(offset);
    }
  }, [isAdmin, loadAudit, offset]);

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
          <h1 className="staff-page-title">Lịch sử</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Nhật ký kiểm toán toàn diện các thao tác hệ thống, phân quyền và dữ liệu vận hành
          </p>
        </div>
        <div className="staff-page-actions">
          <button
            type="button"
            className="staff-btn staff-btn-secondary"
            onClick={() => loadAudit(offset)}
            disabled={loading}
          >
            {loading ? "Đang tải…" : "Tải lại"}
          </button>
        </div>
      </div>

      {error && (
        <div className="staff-alert staff-alert-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="staff-btn staff-btn-sm staff-btn-secondary"
            onClick={() => loadAudit(offset)}
            style={{ marginLeft: "auto" }}
          >
            Thử lại
          </button>
        </div>
      )}

      {/* Audit Table */}
      <div className="staff-table-container">
        <table className="staff-table">
          <thead>
            <tr>
              <th>Thời gian</th>
              <th>Tác nhân</th>
              <th>Hành động</th>
              <th>Mã ticket</th>
              <th>Chi tiết</th>
            </tr>
          </thead>
          <tbody>
            {loading && auditLogs.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ textAlign: "center", padding: "32px" }}>
                  Đang tải lịch sử hoạt động…
                </td>
              </tr>
            ) : auditLogs.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ textAlign: "center", padding: "32px", color: "var(--staff-text-muted)" }}>
                  Không có bản ghi lịch sử nào.
                </td>
              </tr>
            ) : (
              auditLogs.map((item, idx) => {
                const actorDisplay = item.actor_name || item.actor_username || item.actor_id || "Hệ thống";
                const timeDisplay = item.created_at || item.timestamp;
                const formattedTime = timeDisplay ? new Date(timeDisplay).toLocaleString("vi-VN") : "N/A";
                const detailsFormatted =
                  item.details !== null && item.details !== undefined
                    ? JSON.stringify(item.details, null, 2)
                    : "{}";

                return (
                  <tr key={item.id || idx}>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {formattedTime}
                    </td>
                    <td>
                      <strong>{actorDisplay}</strong>
                    </td>
                    <td>
                      <span className="staff-badge staff-badge-neutral">
                        {item.action || item.event_type || "N/A"}
                      </span>
                    </td>
                    <td>
                      {item.ticket_id ? <code>{item.ticket_id}</code> : <span style={{ color: "var(--staff-text-muted)" }}>—</span>}
                    </td>
                    <td style={{ maxWidth: "340px", whiteSpace: "normal" }}>
                      <details style={{ cursor: "pointer" }}>
                        <summary style={{ fontSize: "12px", color: "var(--staff-primary)", fontWeight: "500" }}>
                          Xem dữ liệu
                        </summary>
                        <pre
                          style={{
                            marginTop: "6px",
                            padding: "8px",
                            background: "#f1f5f3",
                            borderRadius: "4px",
                            fontSize: "11px",
                            maxHeight: "180px",
                            overflowY: "auto",
                            whiteSpace: "pre-wrap",
                            wordBreak: "break-all",
                          }}
                        >
                          {detailsFormatted}
                        </pre>
                      </details>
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
          Hiển thị {auditLogs.length} / tổng {total} sự kiện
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
