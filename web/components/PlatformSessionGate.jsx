"use client";

import { useEffect, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import Link from 'next/link';
import { api } from '../lib/api';

// API authorization remains authoritative; this gate clears stale browser views.
export default function PlatformSessionGate({ children }) {
  const path = usePathname(), router = useRouter();
  const [session, setSession] = useState(null), [error, setError] = useState(null);
  const [revision, setRevision] = useState(0), generation = useRef(0);
  useEffect(() => {
    let active = true;
    async function check() {
      const sequence = ++generation.current;
      try {
        const user = await api('/auth/me');
        if (!active || sequence !== generation.current) return;
        if (!user.platform_roles?.includes('OPERATOR')) {
          setSession(null);
          setError({ status: 403, message: 'Tài khoản chưa được cấp quyền vận hành nền tảng.' });
          return;
        }
        setSession({ path, user });
        setError(null);
      } catch (err) {
        if (!active || sequence !== generation.current) return;
        setSession(null);
        setError(err);
        if (err.status === 401) router.replace('/staff/login');
      }
    }
    function invalidate() { setSession(null); check(); }
    function authChanged(event) {
      if (event.detail === null) {
        ++generation.current;
        setSession(null);
        router.replace('/staff/login');
      } else invalidate();
    }
    const storage = event => { if (event.key === 'hm_auth_signal') invalidate(); };
    const visibility = () => { if (!document.hidden) check(); };
    check();
    window.addEventListener('hm_auth_change', authChanged);
    window.addEventListener('storage', storage);
    window.addEventListener('pageshow', invalidate);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', visibility);
    const timer = setInterval(() => { if (!document.hidden) check(); }, 60000);
    return () => {
      active = false;
      ++generation.current;
      clearInterval(timer);
      window.removeEventListener('hm_auth_change', authChanged);
      window.removeEventListener('storage', storage);
      window.removeEventListener('pageshow', invalidate);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', visibility);
    };
  }, [path, router, revision]);
  if (session?.path === path) return children;
  return <main className="pc-main">{error ? <div role="alert" className="pc-error"><p>{error.status === 403 ? 'Quyền vận hành hoặc MFA đã hết hiệu lực. Xác thực lại để tiếp tục.' : error.message}</p>{[401, 403].includes(error.status) ? <Link href="/staff/login">Xác thực MFA</Link> : <button onClick={() => setRevision(v => v + 1)}>Thử tải lại</button>}</div> : <p role="status">Đang kiểm tra phiên đăng nhập…</p>}</main>;
}
