"use client";

import { useEffect } from 'react';
import { usePathname } from 'next/navigation';
import { agencyApiBase, agencyPrefix } from '../lib/agency';

const idleWindow = 30 * 60 * 1000;
const memory = new Map(), pending = new Set();

export default function WebsiteVisitTracker() {
  const pathname = usePathname();
  useEffect(() => {
    const prefix = agencyPrefix(pathname), page = prefix ? pathname.slice(prefix.length) || '/' : pathname;
    if (!/^\/(?:$|homes(?:\/|$)|chat(?:\/|$)|about(?:\/|$)|result(?:\/|$)|demo\/explore(?:\/|$))/.test(page)) return;
    // One browser identity also deduplicates default-host and agency URL aliases.
    // The server scopes uniqueness to the resolved tenant, never to this key.
    const base = agencyApiBase(), key = 'hm_website_visit', now = Date.now();
    let visit = memory.get(key);
    try { visit = JSON.parse(localStorage.getItem(key)) || visit; } catch { /* Storage is optional. */ }
    if (!visit || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(visit.id) || !Number.isFinite(visit.lastSeen) || now - visit.lastSeen >= idleWindow || now < visit.lastSeen) {
      visit = { id: crypto.randomUUID(), lastSeen: now };
    } else visit = { ...visit, lastSeen: now };
    memory.set(key, visit);
    try { localStorage.setItem(key, JSON.stringify(visit)); } catch { /* Reuse the in-memory visit. */ }
    const requestKey = base + ':' + visit.id;
    if (pending.has(requestKey)) return;
    pending.add(requestKey);
    // Tracking is best effort and never blocks browsing or displays transport alerts.
    fetch(base + '/customer/visit', {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: {'Content-Type': 'application/json', 'X-HomeMatch': '1', 'X-HomeMatch-Role': 'CUSTOMER'},
      body: JSON.stringify({ visit_id: visit.id })
    }).catch(() => {}).finally(() => pending.delete(requestKey));
  }, [pathname]);
  return null;
}
