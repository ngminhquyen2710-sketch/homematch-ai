"use client";
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import Brand from './Brand';
import { api } from '../lib/api';
import { announceAuth } from '../lib/staff';
import { staffHome } from '../lib/ai-operations';
import ChatUnreadBadge from './ChatUnreadBadge';
import FirstLoginGuide from './FirstLoginGuide';

export function AgencyPicker({ user }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function select(event) {
    if (!event.target.value || busy) return;
    setBusy(true); setError('');
    try {
      const profile = await api('/auth/workspace', 'POST', { membership_id: event.target.value });
      announceAuth(profile);
      // Mount a fresh page so outstanding requests and agency-specific component state are discarded.
      window.location.assign(staffHome(profile));
    } catch (err) { setError(err.message); setBusy(false); }
  }
  return <div className="agency-picker"><label htmlFor="agency-selection">Đại lý hiện hành</label>
    <select id="agency-selection" value={user.membership_id || ''} disabled={busy} onChange={select}>
      <option value="" disabled>Chọn đại lý…</option>
      {user.memberships?.map(m => <option key={m.id} value={m.id}>{m.name} · {m.role}</option>)}
    </select>{busy && <p role="status">Đang chuyển đại lý…</p>}{error && <p role="alert">{error}</p>}</div>;
}

export default function AgencyFrame({ user, logout, children }) {
  const path = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [sidebarHidden, setSidebarHidden] = useState(false);
  useEffect(() => {
    try { setSidebarHidden(localStorage.getItem('hm_agency_sidebar_hidden') === 'true'); } catch {}
  }, []);
  function toggleSidebar() {
    const next = !sidebarHidden;
    setSidebarHidden(next);
    try { localStorage.setItem('hm_agency_sidebar_hidden', String(next)); } catch {}
  }
  useEffect(() => setMobileOpen(false), [path]);
  const p = user.permissions || {};
  const selected = !!user.membership_id;
  const admin = ['OWNER','ADMIN'].includes(user.membership_role);
  const groups = [
    ['Vận hành', [['/staff','Tổng quan vận hành', admin], ['/staff/projects','Dự án', selected],
      ['/staff/properties','Bất động sản', selected], ['/staff/consultations','Quản lý tư vấn', admin],
      ['/staff/chat','Chat tư vấn', user.sales_capability], ['/staff/audit','Lịch sử thao tác', admin]]],
    ['Dịch vụ đại lý', [['/workspace','Tổng quan dịch vụ', admin], ['/staff/usage','Số dư sử dụng', admin],
      ['/workspace/team','Đội ngũ', p.team_read], ['/workspace/ai','AI', p.ai_manage],
      ['/workspace/billing','Thanh toán', p.billing_manage],
      ['/workspace/offboarding','Xuất và kết thúc', p.billing_manage]]]
  ];
  const active = href => path === href || (href !== '/staff' && href !== '/workspace' && path.startsWith(href+'/'));
  const label = groups.flatMap(([,items]) => items).find(([href]) => active(href))?.[1] || 'Chọn đại lý';
  return <div className={`hm-workspace-app staff-portal ${sidebarHidden ? 'agency-sidebar-hidden' : ''}`}>
    <aside id="agency-sidebar" className="hm-workspace-sidebar" hidden={sidebarHidden}><Brand /><p className="workspace-eyebrow">KHÔNG GIAN ĐẠI LÝ</p>
      {user.memberships?.length > 0 && <AgencyPicker user={user} />}
      <button className="agency-menu-toggle" aria-expanded={mobileOpen} aria-controls="agency-navigation" onClick={()=>setMobileOpen(value=>!value)}>Điều hướng {mobileOpen?'−':'+'}</button>
      <div id="agency-navigation" className={`agency-navigation ${mobileOpen?'is-open':''}`}>
      {groups.map(([title,items]) => items.some(([, ,visible]) => visible) && <section key={title} className="agency-nav-group">
        <h2>{title}</h2><nav aria-label={title} className="workspace-nav">{items.filter(([, ,visible])=>visible).map(([href,text]) =>
          <Link key={href} href={href} aria-current={active(href)?'page':undefined}>{text}{href === '/staff/chat' && <ChatUnreadBadge />}</Link>)}</nav></section>)}
      <div className="hm-workspace-support">
        {user.sales_capability && <a href="/guides/sales-ai.html" target="_blank" rel="noopener noreferrer">Hướng dẫn AI cho chuyên viên</a>}
        {admin && <>
          <Link href="/onboarding">Checklist thiết lập →</Link>
          <Link href="/docs">Hướng dẫn sử dụng ↗</Link>
        </>}
        <Link href="/">Về giao diện demo ↗</Link>
      </div>
      </div>
    </aside><main className="hm-workspace-body" id="main-content"><header className="hm-workspace-topbar">
      <div className="agency-topbar-navigation">
        <button
          type="button"
          className="agency-sidebar-toggle-btn"
          onClick={toggleSidebar}
          aria-controls="agency-sidebar"
          aria-expanded={!sidebarHidden}
          aria-label={sidebarHidden ? 'Hiện điều hướng' : 'Ẩn điều hướng'}
          title={sidebarHidden ? 'Hiện điều hướng' : 'Ẩn điều hướng'}
        >
          <span className="sr-only">{sidebarHidden ? 'Hiện điều hướng' : 'Ẩn điều hướng'}</span>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect width="18" height="18" x="3" y="3" rx="2" />
            <path d="M9 3v18" />
            {sidebarHidden ? <path d="m14 9 3 3-3 3" /> : <path d="m16 15-3-3 3-3" />}
          </svg>
        </button>
        <div className="agency-topbar-heading">
          {user.tenant_name && <span className="agency-topbar-tenant">{user.tenant_name}</span>}
          <h1 className="agency-topbar-title">{label}</h1>
        </div>
      </div><div><span>{user.username} · {user.membership_role || 'Chưa chọn đại lý'}</span><button onClick={logout}>Đăng xuất</button></div>
    </header>{children}</main>
    <FirstLoginGuide key={`${user.id}-${user.membership_id}`} user={user} prepare={() => { setSidebarHidden(false); setMobileOpen(true); }} />
  </div>;
}
