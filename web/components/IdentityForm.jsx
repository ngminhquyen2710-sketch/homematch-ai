"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "../lib/api";

const modes = {
  accept: { title: "Tham gia không gian làm việc", endpoint: "/auth/invitation/accept", success: "Đã xác minh lời mời. Bạn có thể đăng nhập bằng email nhận lời mời." },
  claim: { title: "Xác nhận chủ sở hữu", endpoint: "/auth/owner-claim/accept", success: "Đã xác minh chủ sở hữu. Bạn có thể đăng nhập bằng email nhận liên kết." },
  reset: { title: "Đặt lại mật khẩu", endpoint: "/auth/reset", success: "Mật khẩu đã được cập nhật. Vui lòng đăng nhập lại." },
  recovery: { title: "Khôi phục tài khoản", endpoint: "/auth/recovery", success: "Nếu email đủ điều kiện, hướng dẫn khôi phục sẽ được gửi đến bạn." },
};

export default function IdentityForm({ mode }) {
  const spec = modes[mode];
  const [token, setToken] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [recoveryCode, setRecoveryCode] = useState(false);
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const status = useRef(null);
  const submitLock = useRef(false);

  useEffect(() => {
    // Email links carry secrets in a fragment, so they do not enter server URLs.
    const fragment = new URLSearchParams(window.location.hash.slice(1));
    if (fragment.has("token")) {
      setToken(fragment.get("token") || "");
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, []);

  async function submit(event) {
    event.preventDefault();
    if (submitLock.current) return;
    submitLock.current = true;
    setBusy(true);
    setError("");
    try {
      const payload = mode === "recovery" ? { email } : { token, password };
      if (mode === "reset") Object.assign(payload, { code, recovery: recoveryCode });
      await api(spec.endpoint, "POST", payload);
      setToken("");
      setPassword("");
      setCode("");
      setDone(true);
    } catch (failure) {
      setError(failure.message === "MFA_REQUIRED_FOR_PASSWORD_RESET" ? "Tài khoản đã bật MFA. Nhập mã từ ứng dụng xác thực hoặc mã khôi phục để đặt lại mật khẩu." : failure.message);
    } finally {
      submitLock.current = false; setBusy(false);
      requestAnimationFrame(() => status.current?.focus());
    }
  }

  return <div className="staff-login staff-login-wrapper"><section className="staff-login-card" aria-labelledby="identity-title">
    <div className="staff-login-header"><h1 id="identity-title" className="staff-login-title">{spec.title}</h1>
      <p className="staff-login-subtitle">{mode === "recovery" ? "Nhập email đã được xác minh của bạn." : mode === "reset" ? "Dùng liên kết khôi phục trong email và chọn mật khẩu mới." : "Dùng liên kết gửi đến email của bạn. Nếu đã có tài khoản, hãy nhập mật khẩu hiện tại."}</p></div>
    <div ref={status} tabIndex={-1} role={error ? "alert" : "status"}>{error || (done ? spec.success : "")}</div>
    {!done && <form onSubmit={submit} className="staff-form" aria-busy={busy}>
      {mode === "recovery" ? <div className="staff-form-group"><label htmlFor="identity-email" className="staff-label">Email</label>
        <input id="identity-email" type="email" autoComplete="email" required maxLength={254} className="staff-input" value={email} onChange={e => setEmail(e.target.value)} disabled={busy} />
      </div> : <>
        <div className="staff-form-group"><label htmlFor="identity-token" className="staff-label">Mã trong liên kết email</label>
          <input id="identity-token" type="password" autoComplete="off" required minLength={20} maxLength={128} className="staff-input" value={token} onChange={e => setToken(e.target.value)} disabled={busy} /></div>
        <div className="staff-form-group"><label htmlFor="identity-password" className="staff-label">{mode === "reset" ? "Mật khẩu mới" : "Mật khẩu tài khoản"}</label>
          <input id="identity-password" type={visible ? "text" : "password"} autoComplete={mode === "reset" ? "new-password" : "current-password"} required minLength={12} maxLength={200} className="staff-input" value={password} onChange={e => setPassword(e.target.value)} disabled={busy} aria-describedby="identity-password-help" />
          <p id="identity-password-help">Từ 12 đến 200 ký tự.{mode !== "reset" && " Lời mời không thay đổi mật khẩu của tài khoản đã có."}</p>
          <button type="button" className="staff-btn staff-btn-secondary" aria-pressed={visible} onClick={() => setVisible(!visible)}>{visible ? "Ẩn mật khẩu" : "Hiện mật khẩu"}</button></div>
      </>}
      {mode === "reset" && <fieldset className="staff-form-group">
        <legend>Xác thực hai bước (nếu đã bật)</legend>
        <p id="identity-mfa-help">Tài khoản đã bật MFA cần mã xác thực hoặc mã khôi phục. Nếu chưa bật MFA, để trống ô này.</p>
        <label htmlFor="identity-mfa" className="staff-label">{recoveryCode ? "Mã khôi phục MFA" : "Mã xác thực MFA"}</label>
        <input id="identity-mfa" type="password" autoComplete={recoveryCode ? "off" : "one-time-code"} minLength={6} maxLength={100} className="staff-input" value={code} onChange={e => setCode(e.target.value)} aria-describedby="identity-mfa-help" disabled={busy} />
        <label><input type="checkbox" checked={recoveryCode} onChange={e => { setRecoveryCode(e.target.checked); setCode(""); }} disabled={busy} />Dùng mã khôi phục MFA</label>
      </fieldset>}
      <button className="staff-btn staff-btn-primary" type="submit" disabled={busy}>{busy ? "Đang xử lý…" : mode === "recovery" ? "Gửi hướng dẫn" : "Xác nhận"}</button>
    </form>}
    <p><Link href="/staff/login">Đăng nhập</Link></p>
  </section></div>;
}
