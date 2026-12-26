"use client";
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import Brand from './Brand';
import SessionLink from './SessionLink';
import { buyerHref } from '../lib/agency';
import { agencyLinks, demoLinks, isAgencyPath, withinPath } from '../lib/site-navigation';

export default function SiteHeader() {
  const path = usePathname();
  const [open, setOpen] = useState(false);
  useEffect(() => { setOpen(false); }, [path]);
  const within = prefix => withinPath(path, prefix);
  const agency = isAgencyPath(path);
  const links = agency ? agencyLinks : demoLinks.map(([href,label])=>[buyerHref(href,path),label]);
  if (['/staff', '/dev', '/workspace', '/platform'].some(within) || path==='/demo/payment' || path==='/payment/scan') return null;
  return <header className="hm-header"><div className="hm-header-inner"><Brand href={buyerHref('/',path)} caption={agency ? 'Khu đại lý' : 'Tư vấn tìm nhà có AI hỗ trợ'} />
    <button type="button" className="hm-menu-toggle" aria-label={open ? 'Đóng menu điều hướng' : 'Mở menu điều hướng'} aria-expanded={open} aria-controls="public-navigation" onClick={() => setOpen(value => !value)}>{open ? 'Đóng' : 'Menu'}</button>
    <nav id="public-navigation" aria-label={agency ? 'Điều hướng khu đại lý' : 'Điều hướng chính'} className={open ? 'open' : ''}>{links.map(([href,label]) => {
      const selected = href === buyerHref('/',path) ? path === href || path === '/demo/explore' : href === '/agency' ? path === '/agency' || path === '/agency/about' : href === '/docs' && within('/developers') ? true : !href.includes('#') && within(href);
      return <Link key={href} href={href} aria-current={selected ? 'page' : undefined}>{label}</Link>;
    })}</nav><div className="hm-header-actions">{agency ? <>
      <Link className="hm-button" href="/">Về giao diện demo <span aria-hidden="true">↗</span></Link>
      <SessionLink className="hm-button" href="/workspace">Mở workspace <span aria-hidden="true">↗</span></SessionLink>
    </> : <>
      <Link className="hm-button" href={buyerHref('/chat',path)}>Chat chuyên viên <span aria-hidden="true">↗</span></Link>
      <Link className="hm-button secondary" href="/agency">Khu đại lý <span aria-hidden="true">↗</span></Link>
    </>}</div>
  </div></header>;
}
