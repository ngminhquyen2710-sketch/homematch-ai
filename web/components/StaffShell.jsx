"use client";

import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { staffApi, announceAuth } from "../lib/staff";
import { staffHome } from '../lib/ai-operations';
import AgencyFrame from './AgencyFrame';
import ChatUnreadBadge from './ChatUnreadBadge';
import FirstLoginGuide from './FirstLoginGuide';

const StaffContext = createContext({
  user: null,
  refreshSession: async () => {},
  logout: async () => {},
});

export function useStaff() {
  return useContext(StaffContext);
}

const ADMIN_ONLY_ROUTES = ["/staff/accounts", "/staff/consultations", "/staff/audit", '/staff/ai-assistant'];
const SALE_ONLY_ROUTES = ["/staff/chat"];

export default function StaffShell({ children }) {
  const pathname = usePathname();
  const router = useRouter();

  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [authError, setAuthError] = useState(null);
  const [logoutError, setLogoutError] = useState(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const sessionRevision = useRef(0);

  // Restore collapsed state preference
  useEffect(() => {
    try {
      const saved = localStorage.getItem("hm_staff_sidebar_collapsed");
      if (saved !== null) {
        setSidebarCollapsed(saved === "true");
      }
    } catch {}
  }, []);

  const toggleSidebar = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("hm_staff_sidebar_collapsed", String(next));
      } catch {}
      return next;
    });
  };

  const isLoginRoute = ["/staff/login", "/staff/accept", "/staff/owner-claim", "/staff/reset", "/staff/recovery"].includes(pathname);

  // Close mobile navigation on route change
  useEffect(() => {
    setMobileMenuOpen(false);
  }, [pathname]);

  const fetchSession = useCallback(async () => {
    const revision = ++sessionRevision.current;
    try {
      setAuthError(null);
      const data = await staffApi.me();
      if (revision !== sessionRevision.current) return null;
      if (data && ['ADMIN','SALE','DEV'].includes(data.role)) {
        setUser(data);
        if (!isLoginRoute) {
          if (data.role === 'DEV' || data.platform_roles?.includes('DEV') ||
              (data.platform_roles?.includes('OPERATOR') && !data.membership_id) ||
              (data.tenant_mode && !data.membership_id && pathname !== '/workspace/select')) router.replace(staffHome(data));
          else if (data.tenant_mode && pathname === '/staff/accounts') router.replace('/workspace/team');
          else if (data.tenant_mode && pathname === '/staff/ai-assistant') router.replace('/workspace/ai');
        }
        return data;
      } else {
        setUser(null);
        if (!isLoginRoute) {
          router.replace("/staff/login");
        }
        return null;
      }
    } catch (err) {
      if (revision !== sessionRevision.current) return null;
      setUser(null);
      if (err.status === 401) {
        setUser(null);
        if (!isLoginRoute) {
          router.replace("/staff/login");
        }
      } else {
        // Network or 503
        setAuthError(err.message || "Lỗi kết nối máy chủ.");
      }
      return null;
    } finally {
      if (revision === sessionRevision.current) setLoading(false);
    }
  }, [isLoginRoute, router, pathname]);

  const refreshSession = useCallback(async () => {
    return await fetchSession();
  }, [fetchSession]);

  const logout = useCallback(async () => {
    ++sessionRevision.current;
    setUser(null);
    setLogoutError(null);
    try {
      await staffApi.logout();
      announceAuth(null);
      setUser(null);
      router.replace("/staff/login");
    } catch (err) {
      setLogoutError(err.message || "Đăng xuất thất bại. Vui lòng thử lại.");
      setAuthError(err.message || "Đăng xuất thất bại. Vui lòng thử lại.");
    }
  }, [router]);

  // Initial load & periodic refresh
  useEffect(() => {
    fetchSession();

    const handleFocus = () => {
      fetchSession();
    };

    const handleStorage = (e) => {
      if (e.key === "hm_auth_signal") {
        fetchSession();
      }
    };

    const handleAuthChange = () => {
      ++sessionRevision.current;
      setUser(null);
      fetchSession();
    };

    window.addEventListener("focus", handleFocus);
    window.addEventListener("storage", handleStorage);
    window.addEventListener("hm_auth_change", handleAuthChange);

    const interval = setInterval(() => {
      if (typeof document !== "undefined" && !document.hidden) {
        fetchSession();
      }
    }, 15000);

    return () => {
      ++sessionRevision.current;
      window.removeEventListener("focus", handleFocus);
      window.removeEventListener("storage", handleStorage);
      window.removeEventListener("hm_auth_change", handleAuthChange);
      clearInterval(interval);
    };
  }, [fetchSession]);

  const contextValue = {
    user,
    refreshSession,
    logout,
  };

  // Login page rendered with context, outside protected gate
  if (isLoginRoute) {
    return (
      <StaffContext.Provider value={contextValue}>
        <div className="staff-portal">
          {children}
        </div>
      </StaffContext.Provider>
    );
  }

  // Pending session check
  if (loading && !user && !authError) {
    return (
      <div className="staff-portal flex items-center justify-center min-h-screen p-8 text-center" style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center" }}>
        <div className="staff-card p-6 max-w-md w-full">
          <p className="text-base text-gray-700">Đang kiểm tra phiên làm việc…</p>
        </div>
      </div>
    );
  }

  // Server/Network error on auth check
  if (authError && !user) {
    return (
      <div className="staff-portal flex items-center justify-center min-h-screen p-8" style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center" }}>
        <div className="staff-card p-6 max-w-md w-full text-center">
          <div className="staff-alert staff-alert-error" role="alert">
            <span>{authError}</span>
          </div>
          <button
            type="button"
            className="staff-btn staff-btn-primary mt-4"
            onClick={() => {
              setLoading(true);
              fetchSession();
            }}
          >
            Tải lại
          </button>
        </div>
      </div>
    );
  }

  // Unauthenticated and not on login page
  if (!user) {
    return null;
  }
  if (user.role === 'DEV' || user.platform_roles?.includes('DEV')) return null;
  if (user.tenant_mode) {
    if (user.platform_roles?.includes('OPERATOR') && !user.membership_id) return null;
    if (!user.membership_id && pathname !== '/workspace/select') return null;
    if (['/staff/accounts','/staff/ai-assistant'].includes(pathname)) return <p role="status">Đang mở trang quản lý đại lý…</p>;
    const adminRoute = ADMIN_ONLY_ROUTES.some(r => pathname === r || pathname.startsWith(r + '/'));
    const denied = (adminRoute && !['OWNER','ADMIN'].includes(user.membership_role)) ||
      (pathname.startsWith('/staff/chat') && !user.sales_capability);
    return <StaffContext.Provider value={contextValue}><AgencyFrame user={user} logout={logout}>
      {logoutError && <p role="alert">{logoutError}</p>}
      <div className={pathname.startsWith('/staff') ? 'staff-container agency-operations' : 'workspace'} key={`${user.id}-${user.membership_id}-${user.membership_role}`}>
        {denied ? <p role="alert">Bạn không có quyền truy cập trang này.</p> : children}
      </div></AgencyFrame></StaffContext.Provider>;
  }

  // Role checks for specific routes
  const isSale = user.role === "SALE";
  const isAdmin = user.role === "ADMIN";

  const isBlockedForSale = isSale && ADMIN_ONLY_ROUTES.some(r => pathname === r || pathname.startsWith(r + "/"));
  const isBlockedForAdmin = isAdmin && SALE_ONLY_ROUTES.some(r => pathname === r || pathname.startsWith(r + "/"));
  const isAccessDenied = isBlockedForSale || isBlockedForAdmin;

  return (
    <StaffContext.Provider value={contextValue}>
      <div className="staff-app">
        {/* Mobile top bar */}
        <header className="staff-topbar">
          <div className="flex items-center gap-2">
            <span className="font-bold text-white text-base">HomeMatch Staff</span>
          </div>
          <button
            type="button"
            className="staff-mobile-toggle"
            aria-label={mobileMenuOpen ? "Đóng điều hướng" : "Mở điều hướng"}
            aria-expanded={mobileMenuOpen}
            onClick={() => setMobileMenuOpen(prev => !prev)}
          >
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              {mobileMenuOpen ? (
                <path d="M18 6L6 18M6 6l12 12" />
              ) : (
                <path d="M3 12h18M3 6h18M3 18h18" />
              )}
            </svg>
          </button>
        </header>

        {/* Sidebar navigation */}
        <aside
          className={`staff-sidebar ${mobileMenuOpen ? "open" : ""} ${sidebarCollapsed ? "collapsed" : ""}`}
          aria-label="Khung điều hướng nhân viên"
        >
          <div className="staff-sidebar-brand">
            <div className="staff-brand-identity">
              <div className="staff-brand-logo">HM</div>
              <div className="staff-brand-text">
                <span className="staff-brand-name">HomeMatch</span>
                <span className="staff-brand-role">Nội bộ ({user.role})</span>
              </div>
            </div>
            <button
              type="button"
              className="staff-sidebar-collapse-btn"
              onClick={toggleSidebar}
              aria-expanded={!sidebarCollapsed}
              aria-label={sidebarCollapsed ? "Mở rộng thanh điều hướng" : "Thu gọn thanh điều hướng"}
              title={sidebarCollapsed ? "Mở rộng thanh điều hướng" : "Thu gọn thanh điều hướng"}
            >
              <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: sidebarCollapsed ? "22px" : "18px" }}>
                {sidebarCollapsed ? "chevron_right" : "chevron_left"}
              </span>
            </button>
          </div>

          <nav className="staff-nav" aria-label="Điều hướng nhân viên">
            {user?.membership_id && <>
              <Link href="/workspace" className="staff-nav-link"><span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">business</span><span className="staff-nav-text">Dịch vụ đại lý</span></Link>
              <Link href="/staff/usage" className={`staff-nav-link ${pathname === '/staff/usage' ? 'active' : ''}`}><span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">data_usage</span><span className="staff-nav-text">Số dư của tôi</span></Link>
            </>}
            <Link
              href="/staff"
              className={`staff-nav-link ${pathname === "/staff" ? "active" : ""}`}
              title={sidebarCollapsed ? "Tổng quan" : undefined}
            >
              <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">dashboard</span>
              <span className="staff-nav-text">Tổng quan</span>
            </Link>

            <Link
              href="/staff/projects"
              className={`staff-nav-link ${pathname.startsWith("/staff/projects") ? "active" : ""}`}
              title={sidebarCollapsed ? "Dự án" : undefined}
            >
              <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">apartment</span>
              <span className="staff-nav-text">Dự án</span>
            </Link>

            <Link
              href="/staff/properties"
              className={`staff-nav-link ${pathname.startsWith("/staff/properties") ? "active" : ""}`}
              title={sidebarCollapsed ? "Căn hộ" : undefined}
            >
              <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">home</span>
              <span className="staff-nav-text">Căn hộ</span>
            </Link>

            {isAdmin && (
              <>
                <Link href='/staff/ai-assistant' className={`staff-nav-link ${pathname.startsWith('/staff/ai-assistant') ? 'active' : ''}`} title={sidebarCollapsed ? 'AI Assistant' : undefined}>
                  <span className='staff-nav-icon material-symbols-outlined' aria-hidden='true'>smart_toy</span>
                  <span className='staff-nav-text'>AI Assistant</span>
                </Link>
                <Link
                  href="/staff/accounts"
                  className={`staff-nav-link ${pathname.startsWith("/staff/accounts") ? "active" : ""}`}
                  title={sidebarCollapsed ? "Nhân viên" : undefined}
                >
                  <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">group</span>
                  <span className="staff-nav-text">Nhân viên</span>
                </Link>

                <Link
                  href="/staff/consultations"
                  className={`staff-nav-link ${pathname.startsWith("/staff/consultations") ? "active" : ""}`}
                  title={sidebarCollapsed ? "Tư vấn" : undefined}
                >
                  <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">support_agent</span>
                  <span className="staff-nav-text">Tư vấn</span>
                </Link>

                <Link
                  href="/staff/audit"
                  className={`staff-nav-link ${pathname.startsWith("/staff/audit") ? "active" : ""}`}
                  title={sidebarCollapsed ? "Lịch sử" : undefined}
                >
                  <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">history</span>
                  <span className="staff-nav-text">Lịch sử</span>
                </Link>
              </>
            )}

            {isSale && (
              <Link
                href="/staff/chat"
                className={`staff-nav-link ${pathname.startsWith("/staff/chat") ? "active" : ""}`}
                title={sidebarCollapsed ? "Hội thoại" : undefined}
              >
                <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true">chat</span>
                <span className="staff-nav-text">Hội thoại</span><ChatUnreadBadge />
              </Link>
            )}
          </nav>

          <div className="staff-sidebar-footer">
            {logoutError && (
              <div className="staff-alert staff-alert-error" role="alert" style={{ margin: "4px 0", padding: "6px 8px" }}>
                <span>{logoutError}</span>
              </div>
            )}
            <div className="staff-user-summary">
              <span className="staff-user-name" title={user.username}>{user.username}</span>
              <span className="staff-user-role-tag">{user.role}</span>
            </div>

            <div className="staff-nav-footer-links">
              <Link href="/" className="staff-public-link" title={sidebarCollapsed ? "Về trang chủ" : undefined}>
                <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true" style={{ fontSize: "18px" }}>arrow_back</span>
                <span>Về trang chủ</span>
              </Link>

              <button
                type="button"
                className="staff-logout-btn"
                onClick={logout}
                title={sidebarCollapsed ? "Đăng xuất" : undefined}
              >
                <span className="staff-nav-icon material-symbols-outlined" aria-hidden="true" style={{ fontSize: "18px" }}>logout</span>
                <span>Đăng xuất</span>
              </button>
            </div>
          </div>
        </aside>

        {mobileMenuOpen && (
          <button
            type="button"
            className="staff-sidebar-backdrop"
            aria-label="Đóng điều hướng"
            onClick={() => setMobileMenuOpen(false)}
          />
        )}

        {/* Main Content Area */}
        <main className={`staff-main ${sidebarCollapsed ? "collapsed" : ""}`} id="main-content">
          <div className="staff-container" key={`${user.id}-${user.role}`}>
            {isAccessDenied ? (
              <div className="staff-card" style={{ padding: "32px", textAlign: "center" }}>
                <h2 className="staff-page-title" style={{ marginBottom: "16px", color: "var(--staff-error)" }}>
                  Từ chối truy cập
                </h2>
                <p className="text-gray-700" style={{ fontSize: "16px" }}>
                  Bạn không có quyền truy cập trang này.
                </p>
                <div style={{ marginTop: "24px" }}>
                  <Link href="/staff" className="staff-btn staff-btn-primary">
                    Về trang tổng quan
                  </Link>
                </div>
              </div>
            ) : (
              children
            )}
          </div>
        </main>
        <FirstLoginGuide key={user.id} user={user} prepare={() => { setSidebarCollapsed(false); setMobileMenuOpen(true); }} />
      </div>
    </StaffContext.Provider>
  );
}
