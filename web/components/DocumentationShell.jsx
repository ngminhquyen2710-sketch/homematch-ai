"use client";
import SessionLink from './SessionLink';
import { useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import './DocumentationShell.css';

export default function DocumentationShell({ api = false, title, description, items, toc = [], children }) {
  const path = usePathname();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const base = api ? '/developers' : '/docs';
  const filtered = items.filter(item => `${item.title} ${item.keywords || ''}`.toLocaleLowerCase('vi').includes(query.toLocaleLowerCase('vi')));
  return <div className="hm-docs"><aside className="hm-docs-sidebar">
    {api ? (
      <div role="navigation" className="hm-docs-switch" aria-label="Loại tài liệu"><Link href="/docs">← Hướng dẫn</Link><Link href="/developers" aria-current="page">API <span aria-hidden="true">↗</span></Link></div>
    ) : (
      <div className="hm-docs-sidebar-header"><p className="hm-kicker">HOMEMATCH</p><h2>Tài liệu hướng dẫn</h2></div>
    )}
    <button className="hm-docs-toggle" aria-expanded={open} aria-controls="docs-menu" onClick={() => setOpen(value => !value)}>Mục lục tài liệu {open ? '−' : '+'}</button>
    <div id="docs-menu" className={open ? 'hm-docs-menu open' : 'hm-docs-menu'}>
      <label className="hm-docs-search">Tìm chủ đề<input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder={api ? 'Scope, search, lỗi…' : 'Thanh toán, đội ngũ…'} /></label>
      <p className="hm-docs-section-label">{api ? 'TÀI LIỆU TÍCH HỢP' : 'SỬ DỤNG HOMEMATCH'}</p>
      <nav aria-label={api ? 'Điều hướng tài liệu API' : 'Điều hướng hướng dẫn'}><Link href={base} aria-current={path === base ? 'page' : undefined}>Tổng quan</Link>{filtered.map(item => <Link key={item.slug} href={`${base}/${item.slug}`} aria-current={path === `${base}/${item.slug}` ? 'page' : undefined} onClick={() => setOpen(false)}>{item.title}</Link>)}</nav>
      {filtered.length === 0 && <p role="status" className="hm-note">Không có chủ đề phù hợp. Thử từ khóa khác.</p>}
      <div className="hm-docs-help"><strong>{api ? 'Tích hợp từ backend' : 'Đã có tài khoản?'}</strong><p>{api ? 'Không đưa khóa bí mật vào trình duyệt.' : 'Mở không gian hiện hành để xem dữ liệu và quyền thực tế.'}</p><SessionLink href={api ? '/workspace/keys' : '/workspace'}>{api ? 'Quản lý khóa API' : 'Mở workspace'} →</SessionLink></div>
    </div></aside>
    <main className="hm-docs-article"><nav className="hm-docs-breadcrumb" aria-label="Đường dẫn tài liệu"><Link href="/agency">Khu đại lý</Link><span>/</span><Link href={base}>{api ? 'API' : 'Hướng dẫn'}</Link></nav><header><p className="hm-kicker">{api ? 'DEVELOPER DOCUMENTATION / V1' : 'HOMEMATCH GUIDES'}</p><h1>{title}</h1>{description && <p className="hm-docs-description">{description}</p>}</header><div className="hm-docs-content">{children}</div><div className="hm-docs-bottom"><p>Tài liệu pilot · Quyền truy cập phụ thuộc vai trò và trạng thái dịch vụ.</p>{api ? <Link href="/docs">Hướng dẫn vận hành workspace →</Link> : <Link href="/workspace">Mở workspace quản lý →</Link>}</div></main>
    <aside className="hm-docs-toc" aria-label="Trên trang này"><strong>Trên trang này</strong>{toc.map(item => <a key={item.id} href={`#${item.id}`}>{item.title}</a>)}<Link href="/demo">Xem demo tham chiếu ↗</Link></aside>
  </div>;
}
