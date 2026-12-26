"use client";
import { useEffect, useState } from 'react';
import { api } from '../lib/api';

export default function ChatUnreadBadge() {
  const [count, setCount] = useState(0);
  const [stale, setStale] = useState(false);
  useEffect(() => {
    let active = true;
    const refresh = async () => {
      if (document.hidden) return;
      try {
        const data = await api('/sale/conversations/unread');
        if (active) { setCount(data.conversations || 0); setStale(false); }
      } catch { if (active) setStale(true); }
    };
    refresh();
    const timer = setInterval(refresh, 5000);
    window.addEventListener('hm-chat-read', refresh);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => { active = false; clearInterval(timer); window.removeEventListener('hm-chat-read', refresh); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, []);
  if (!count && !stale) return null;
  return <span className={`chat-unread-badge ${stale ? 'is-stale' : ''}`} title={stale ? 'Chưa cập nhật được tin mới. Kiểm tra kết nối.' : `${count} hội thoại chưa đọc`} aria-label={stale ? 'Chưa cập nhật được tin mới' : `${count} hội thoại chưa đọc`}>{count > 99 ? '99+' : count || '…'}</span>;
}
