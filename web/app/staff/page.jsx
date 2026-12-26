"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { useStaff } from "../../components/StaffShell";
import { staffApi } from "../../lib/staff";

export default function StaffOverviewPage() {
  const { user } = useStaff();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await staffApi.overview();
      setData(res);
    } catch (err) {
      setError(err.message || "Không thể tải số liệu tổng quan.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  const isAdmin = user?.role === "ADMIN";
  const isSale = user?.role === "SALE";

  return (
    <div>
      <div className="staff-page-header">
        <div>
          <h1 className="staff-page-title">Tổng quan</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Chào mừng {user?.username} ({user?.role}) quay trở lại cổng thông tin nội bộ HomeMatch
          </p>
        </div>
        <div className="staff-page-actions">
          <button
            type="button"
            className="staff-btn staff-btn-secondary"
            onClick={loadOverview}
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
            onClick={loadOverview}
            style={{ marginLeft: "auto" }}
          >
            Thử lại
          </button>
        </div>
      )}

      {loading && !data && (
        <div className="staff-card" style={{ textAlign: "center", padding: "40px 20px" }}>
          <p style={{ color: "var(--staff-text-muted)" }}>Đang tải số liệu tổng quan…</p>
        </div>
      )}

      {data && (
        <>
          <div className="staff-stats-grid">
            <div className="staff-stat-card">
              <span className="staff-stat-label">Dự án</span>
              <span className="staff-stat-value">{data.projects ?? 0}</span>
              <span style={{ fontSize: "12px", color: "var(--staff-text-muted)" }}>
                Hồ sơ dự án trong hệ thống
              </span>
            </div>

            <div className="staff-stat-card">
              <span className="staff-stat-label">Căn hộ</span>
              <span className="staff-stat-value">{data.properties ?? 0}</span>
              <span style={{ fontSize: "12px", color: "var(--staff-text-muted)" }}>
                Căn hộ trong kho dữ liệu
              </span>
            </div>

            <div className="staff-stat-card">
              <span className="staff-stat-label">Tư vấn đang mở</span>
              <span className="staff-stat-value">{data.open ?? 0}</span>
              <span style={{ fontSize: "12px", color: "var(--staff-text-muted)" }}>
                {isAdmin ? "Toàn bộ phiên tư vấn đang hoạt động" : "Phiên tư vấn của bạn và đang chờ"}
              </span>
            </div>

            <div className="staff-stat-card">
              <span className="staff-stat-label">Đã đóng</span>
              <span className="staff-stat-value">{data.closed ?? 0}</span>
              <span style={{ fontSize: "12px", color: "var(--staff-text-muted)" }}>
                Phiên tư vấn đã kết thúc
              </span>
            </div>

            <div className="staff-stat-card">
              <span className="staff-stat-label">Chưa phân công</span>
              <span className="staff-stat-value">{data.unassigned ?? 0}</span>
              <span style={{ fontSize: "12px", color: "var(--staff-text-muted)" }}>
                Yêu cầu tư vấn mới chờ tiếp nhận
              </span>
            </div>
          </div>

          <div className="staff-card">
            <div className="staff-card-header">
              <h2 className="staff-card-title">Truy cập nhanh</h2>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "12px" }}>
              <Link href="/staff/projects" className="staff-btn staff-btn-secondary">
                Quản lý Dự án
              </Link>
              <Link href="/staff/properties" className="staff-btn staff-btn-secondary">
                Quản lý Căn hộ
              </Link>
              {isAdmin && (
                <>
                  <Link href="/staff/accounts" className="staff-btn staff-btn-secondary">
                    Quản lý Nhân viên
                  </Link>
                  <Link href="/staff/consultations" className="staff-btn staff-btn-secondary">
                    Giám sát Tư vấn
                  </Link>
                  <Link href="/staff/audit" className="staff-btn staff-btn-secondary">
                    Lịch sử Hoạt động
                  </Link>
                </>
              )}
              {isSale && (
                <Link href="/staff/chat" className="staff-btn staff-btn-primary">
                  Không gian Hội thoại
                </Link>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
