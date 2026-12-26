"use client";
import { createContext, useContext, useEffect, useState } from 'react';
import { api } from '../lib/api';
const PublicSession = createContext(null);
export const usePublicSession = () => useContext(PublicSession);
export default function PublicSessionProvider({ children }) {
  const [user, setUser] = useState(null);
  useEffect(() => {
    let active = true, revision = 0;
    const check = () => {
      const current = ++revision;
      api('/auth/me').then(value => { if (active && current === revision) setUser(value); })
        .catch(() => { if (active && current === revision) setUser(null); });
    };
    const changed = event => { ++revision; setUser(event.detail || null); };
    check();
    window.addEventListener('hm_auth_change', changed);
    window.addEventListener('focus', check);
    window.addEventListener('storage', check);
    return () => { active = false; window.removeEventListener('hm_auth_change', changed); window.removeEventListener('focus', check); window.removeEventListener('storage', check); };
  }, []);
  return <PublicSession.Provider value={user}>{children}</PublicSession.Provider>;
}
