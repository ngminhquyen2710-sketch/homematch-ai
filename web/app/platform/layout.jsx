"use client";

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useRef, useState } from 'react';
import Brand from '../../components/Brand';
import PlatformSessionGate from '../../components/PlatformSessionGate';
import { announceAuth } from '../../lib/staff';
import { api } from '../../lib/api';
import './platform.css';
import '../../components/platform-workbench.css';
const links = [['/platform', 'Tổng quan'], ['/platform/tenants', 'Đại lý'], ['/platform/ai', 'AI toàn nền tảng'], ['/platform/identities', 'Tài khoản & quyền'], ['/platform/operations', 'Vận hành'], ['/platform/audit', 'Nhật ký'], ['/platform/settings', 'Cài đặt']];
export default function PlatformLayout({
  children
}) {
  const path = usePathname(),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false),
    [signedOut, setSignedOut] = useState(false),
    [menuOpen, setMenuOpen] = useState(false);
  const logoutLock = useRef(false);
  async function logout() {
    if (logoutLock.current) return;
    logoutLock.current = true;
    setBusy(true);
    setSignedOut(true);
    setError('');
    try {
      await api('/auth/logout', 'POST');
      announceAuth(null);
      // A new document discards prefetched routes and all in-memory admin drafts.
      window.location.replace('/staff/login');
    } catch (e) {
      setError('Chưa xác nhận được đăng xuất. Dữ liệu đã được ẩn; bấm Đăng xuất để thử lại.');
    } finally {
      setBusy(false);
      logoutLock.current = false;
    }
  }
  if (path === '/platform/login') return children;
  return <div className="hm-platform-app"><aside data-menu-open={menuOpen}><div className="hm-platform-menu-heading"><Brand /><button className="hm-platform-menu-toggle" aria-expanded={menuOpen} aria-controls="platform-navigation" onClick={() => setMenuOpen(v => !v)}>Menu</button></div><nav id="platform-navigation" aria-label="Vận hành nền tảng">{links.map(([href, title]) => <Link href={href} key={href} onClick={() => setMenuOpen(false)} aria-current={(href === '/platform' ? path === href : path === href || path.startsWith(href + '/')) ? 'page' : undefined}>{title}</Link>)}</nav><div className="hm-platform-help"><p>Quyền vận hành · Xác thực MFA cho các thao tác.</p><Link href="/staff/login">Xác thực lại MFA</Link><button onClick={logout} disabled={busy}>{busy ? 'Đang đăng xuất…' : 'Đăng xuất'}</button>{error && <p role="alert">{error}</p>}<Link href="/">Về trang giới thiệu</Link></div></aside><div className="hm-platform-body"><header>HomeMatch <span>/ Console vận hành</span></header>{signedOut ? <main className="pc-main"><p role="status">{busy ? 'Đang đăng xuất…' : 'Dữ liệu đã được ẩn.'}</p></main> : <PlatformSessionGate>{children}</PlatformSessionGate>}</div></div>;
}
