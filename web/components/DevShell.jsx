"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { staffApi, announceAuth } from "../lib/staff";
import { staffHome } from "../lib/ai-operations";
import styles from "./AiOperations.module.css";

export default function DevShell({ children }) {
  const router = useRouter();
  const [user, setUser] = useState(null);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(true);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutFailed, setLogoutFailed] = useState(false);
  const generation = useRef(0);
  const stopped = useRef(false);
  const check = useCallback(async () => {
    const sequence = ++generation.current;
    try {
      const result = await staffApi.me();
      if (stopped.current || sequence !== generation.current) return;
      if (result.tenant_mode ? !result.platform_roles?.includes('DEV') : result.role !== "DEV") {
        setUser(null); router.replace(staffHome(result)); return;
      }
      setUser(result); setError("");
    } catch (err) {
      if (stopped.current || sequence !== generation.current) return;
      setUser(null);
      if (err.status === 401) router.replace("/staff/login");
      else setError("Không xác minh được phiên. Dữ liệu đã được ẩn; hãy thử lại.");
    } finally {
      if (!stopped.current && sequence === generation.current) setChecking(false);
    }
  }, [router]);
  useEffect(() => {
    stopped.current = false; check();
    const invalidate = () => { setUser(null); check(); };
    const storage = e => { if (e.key === "hm_auth_signal") invalidate(); };
    const visibility = () => { if (!document.hidden) invalidate(); };
    window.addEventListener("hm_auth_change", invalidate);
    window.addEventListener("storage", storage);
    window.addEventListener("pageshow", invalidate);
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", visibility);
    const timer = setInterval(() => { if (!document.hidden) check(); }, 15000);
    return () => {
      stopped.current = true; generation.current++;
      clearInterval(timer);
      window.removeEventListener("hm_auth_change", invalidate);
      window.removeEventListener("storage", storage);
      window.removeEventListener("pageshow", invalidate);
      window.removeEventListener("focus", check);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [check]);
  async function logout() {
    generation.current++; setUser(null); setLoggingOut(true); setError("");
    try {
      await staffApi.logout();
      stopped.current = true; announceAuth(null); router.replace("/staff/login");
    } catch {
      setLogoutFailed(true);
      setError("Chưa xác nhận được đăng xuất trên máy chủ. Dữ liệu đã được ẩn. Bấm Đăng xuất để thử lại.");
    } finally { setLoggingOut(false); }
  }
  return <div className={styles.workspace} data-dev-workspace>
    <header className={styles.header}>
      <div><span className={styles.brand}>HomeMatch</span><span className={styles.badge}>DEV · Read only</span></div>
      <div className={styles.actions}><span>{user?.username}</span>
        <button className={styles.logout} type="button" onClick={logout} disabled={loggingOut}>
          {loggingOut ? "Đang đăng xuất…" : "Đăng xuất"}
        </button></div>
    </header>
    <main className={styles.main}>
      {error && <div className={styles.error} role="alert">{error} {!logoutFailed && <button onClick={check}>Thử lại</button>}</div>}
      {checking && <p role="status">Đang kiểm tra phiên làm việc…</p>}
      {user && !loggingOut && !logoutFailed ? children : !checking && !error && !loggingOut ? <p>Đang chuyển đến trang đăng nhập…</p> : null}
    </main>
  </div>;
}
