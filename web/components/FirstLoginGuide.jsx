"use client";

import { useCallback, useEffect, useRef, useState } from 'react';
import { usePathname } from 'next/navigation';
import { api } from '../lib/api';
import { actionHelp, navigationHelp } from '../lib/first-login-guide';
import './first-login-guide.css';

export default function FirstLoginGuide({ user, prepare }) {
  const pathname = usePathname();
  const eligible = ['ADMIN', 'SALE'].includes(user.role) && (!user.tenant_mode || !!user.membership_id);
  const [open, setOpen] = useState(eligible && user.show_first_login_guide === true);
  const [steps, setSteps] = useState([]);
  const [index, setIndex] = useState(0);
  const [position, setPosition] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const card = useRef(null);
  const replay = useRef(null);
  const prepareRef = useRef(prepare);
  prepareRef.current = prepare;

  // Each page has its own controls; start its explanations at the first step.
  useEffect(() => { setIndex(0); }, [pathname]);

  useEffect(() => {
    if (!open || !eligible) return;
    const root = replay.current?.closest('.staff-app, .hm-workspace-app');
    if (!root) return;
    const originals = new Map();
    function collect() {
      const next = [];
      const seen = new Set();
      root.querySelectorAll('a[href], button, [data-guide]').forEach(element => {
        if (element.closest('.first-login-guide') || !element.getClientRects().length || element.closest('[hidden]')) return;
        const clone = element.cloneNode(true);
        clone.querySelectorAll('svg, .material-symbols-outlined, .chat-unread-badge').forEach(icon => icon.remove());
        const label = element.getAttribute('aria-label') || clone.textContent.trim().replace(/\s+/g, ' ');
        const href = element.getAttribute('href');
        const nav = navigationHelp[href];
        const text = element.dataset.guide || nav?.[1] || actionHelp[label];
        if (!text) return;
        if (!originals.has(element)) originals.set(element, element.getAttribute('title'));
        element.setAttribute('title', text);
        // Navigation is explained once; repeated row actions have the same meaning.
        const id = href || label;
        if (seen.has(id)) return;
        seen.add(id);
        next.push({ id, title: nav?.[0] || label, text, element, navigation: !!nav });
      });
      next.sort((a, b) => Number(b.navigation) - Number(a.navigation));
      setSteps(previous => previous.length === next.length && previous.every((step, i) => step.element === next[i].element && step.text === next[i].text) ? previous : next.map(step => previous.find(old => old.element === step.element && old.text === step.text) || step));
    }
    // Parent shells close mobile menus on route changes. Open after those effects.
    const frame = requestAnimationFrame(() => { prepareRef.current?.(); collect(); });
    const observer = new MutationObserver(collect);
    observer.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'hidden', 'aria-label'] });
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      originals.forEach((title, element) => title === null ? element.removeAttribute('title') : element.setAttribute('title', title));
    };
  }, [open, eligible, pathname, user.id, user.membership_id, user.role]);

  const safeIndex = Math.min(index, Math.max(0, steps.length - 1));
  const step = steps[safeIndex];
  useEffect(() => {
    if (!open || !step) return;
    const element = step.element;
    const description = element.getAttribute('aria-describedby');
    element.classList.add('first-login-guide-target');
    element.setAttribute('aria-describedby', 'first-login-guide-description');
    element.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
    function place() {
      const rect = element.getBoundingClientRect();
      const width = Math.min(360, window.innerWidth - 24);
      const height = card.current?.offsetHeight || 290;
      const left = rect.right + 16 + width <= window.innerWidth - 12 ? rect.right + 16 : Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
      const top = left > rect.right ? rect.top : (rect.bottom + 12 + height < window.innerHeight ? rect.bottom + 12 : rect.top - height - 12);
      setPosition({ left, top: Math.max(12, Math.min(top, window.innerHeight - height - 12)), width });
    }
    place();
    card.current?.focus({ preventScroll: true });
    const resize = new ResizeObserver(place);
    if (card.current) resize.observe(card.current);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      element.classList.remove('first-login-guide-target');
      if (description === null) element.removeAttribute('aria-describedby');
      else element.setAttribute('aria-describedby', description);
      resize.disconnect();
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [open, step]);

  const dismiss = useCallback(async () => {
    if (busy) return;
    setBusy(true); setError('');
    try {
      await api('/auth/guide/dismiss', 'POST', {});
      setOpen(false);
      requestAnimationFrame(() => replay.current?.focus());
    } catch (err) { setError('Chưa lưu được trạng thái hướng dẫn. Nhấn Bỏ qua để thử lại.'); }
    finally { setBusy(false); }
  }, [busy]);

  useEffect(() => {
    if (!open) return;
    const escape = event => { if (event.key === 'Escape') { event.preventDefault(); dismiss(); } };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [open, dismiss]);

  if (!eligible) return null;
  return <div className="first-login-guide">
    <button ref={replay} type="button" className="first-login-guide-replay" hidden={open} onClick={() => { setIndex(0); setError(''); setOpen(true); }}>Hướng dẫn giao diện</button>
    {open && <section ref={card} className="first-login-guide-card" style={position || { right: 12, top: 80 }} role="dialog" aria-modal="false" aria-labelledby="first-login-guide-title" aria-describedby="first-login-guide-description" tabIndex={-1}>
      <div className="first-login-guide-progress" aria-live="polite">Hướng dẫn {user.role === 'ADMIN' ? 'quản trị viên' : 'chuyên viên'} · {steps.length ? `${safeIndex + 1}/${steps.length}` : 'Đang mở…'}</div>
      <h2 id="first-login-guide-title">{step?.title || 'Làm quen với HomeMatch'}</h2>
      <p id="first-login-guide-description">{step?.text || 'Bạn có thể bỏ qua hướng dẫn và bắt đầu làm việc ngay.'}</p>
      <p className="first-login-guide-hint">Bạn vẫn có thể mở trang và thao tác bình thường. Di chuột hoặc đặt con trỏ vào nút để xem gợi ý.</p>
      {error && <p role="alert">{error}</p>}
      <div className="first-login-guide-actions">
        <button type="button" disabled={busy} onClick={dismiss}>Bỏ qua</button>
        <button type="button" disabled={busy || safeIndex === 0} onClick={() => setIndex(safeIndex - 1)}>Quay lại</button>
        <button type="button" className="first-login-guide-next" disabled={busy || !steps.length} onClick={() => safeIndex === steps.length - 1 ? dismiss() : setIndex(safeIndex + 1)}>{busy ? 'Đang lưu…' : safeIndex === steps.length - 1 ? 'Hoàn tất' : 'Tiếp theo'}</button>
      </div>
    </section>}
  </div>;
}
