"use client";

import React, { useState, useEffect, useRef } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useStaff } from "../../../components/StaffShell";
import { staffApi, announceAuth } from "../../../lib/staff";
import { staffHome } from '../../../lib/ai-operations';
import { api } from '../../../lib/api';
import { authErrorMessage } from '../../../lib/auth-errors';

export default function StaffLoginPage() {
  const router = useRouter();
  const { user, refreshSession } = useStaff();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [challenge, setChallenge] = useState(null);
  const [secret, setSecret] = useState("");
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [codes, setCodes] = useState(null);
  const [verified, setVerified] = useState(null);
  const [demoAccounts, setDemoAccounts] = useState([]);
  const errorRef = useRef(null);

  // Loi dang nhap: dua tieu diem vao banner de nguoi dung (va trinh doc man hinh) thay ngay
  useEffect(() => { if (error) errorRef.current?.focus(); }, [error]);

  useEffect(() => {
    let active = true;
    api('/auth/demo').then(result => { if (active) setDemoAccounts(result.accounts || []); }).catch(() => {});
    return () => { active = false; };
  }, []);

  async function loginDemo(account) {
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const result = await api('/auth/demo', 'POST', { account });
      setPassword('');
      // Enter the existing operations UI directly with a fresh shell/session.
      window.location.assign(result.role === 'SALE' ? '/staff/chat' : '/staff');
    } catch (failure) {
      setError(authErrorMessage(failure, 'Không thể đăng nhập demo. Vui lòng thử lại.'));
      setSubmitting(false);
    }
  }

  // If already authenticated, redirect to /staff
  useEffect(() => {
    if (user) {
      router.replace(staffHome(user));
    }
  }, [user, router]);

  // Clean password on unmount
  useEffect(() => {
    return () => {
      setPassword("");
    };
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (submitting) return;

    setError(null);
    setSubmitting(true);

    try {
      const result = await staffApi.login(username, password);
      // Clear password in memory on success
      setPassword("");
      if (result.mfa_required) {
        setChallenge(result.challenge);
        if (result.enrollment_required) {
          const setup = await api('/auth/mfa/setup', 'POST', { challenge: result.challenge });
          setSecret(setup.secret);
        }
        setSubmitting(false);
        return;
      }
      announceAuth(result);
      await refreshSession();
      router.replace(staffHome(result));
    } catch (err) {
      // Keep username on failure; clear the rejected password so the next attempt is deliberate
      setPassword("");
      // Backend co the tra chuoi tieng Anh (vd "Credentials are unavailable") -> luon hien tieng Viet
      setError(authErrorMessage(err));
      setSubmitting(false);
    }
  };

  async function finishLogin(result) {
    announceAuth(result);
    await refreshSession();
    router.replace(staffHome(result));
  }

  async function verifyMFA(event) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const result = await api('/auth/mfa/verify', 'POST', { challenge, code, recovery });
      setSecret("");
      setCode("");
      setChallenge(null);
      const { recovery_codes, ...profile } = result;
      if (recovery_codes) {
        setCodes(recovery_codes);
        setVerified(profile);
      } else await finishLogin(profile);
    } catch (failure) {
      setError(authErrorMessage(failure, 'Không thể xác thực mã. Vui lòng thử lại.'));
    } finally { setSubmitting(false); }
  }

  return (
    <div className="staff-login staff-login-wrapper">
      <div className="staff-login-card">
        <div className="staff-login-header">
          <div
            style={{
              width: "48px",
              height: "48px",
              borderRadius: "12px",
              background: "var(--staff-primary)",
              color: "#ffffff",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: "20px",
              fontWeight: "700",
              margin: "0 auto",
            }}
          >
            HM
          </div>
          <h1 className="staff-login-title">Cổng thông tin nội bộ</h1>
          <p className="staff-login-subtitle">Đăng nhập tài khoản được cấp cho bạn</p>
        </div>

        {error && (
          <div ref={errorRef} tabIndex={-1} className="staff-alert staff-alert-error staff-login-error"
            role="alert" aria-live="assertive" data-testid="login-error">
            <span aria-hidden="true" className="material-symbols-outlined">error</span>
            <span><strong>Đăng nhập không thành công.</strong> {error}</span>
          </div>
        )}

        {codes ? <section aria-labelledby="recovery-title">
          <h2 id="recovery-title">Lưu mã khôi phục</h2>
          <p>Mỗi mã dùng một lần. Lưu ở nơi an toàn trước khi tiếp tục.</p>
          <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{codes.join('\n')}</pre>
          <button className="staff-btn staff-btn-primary" onClick={() => { setCodes(null); setVerified(null); finishLogin(verified); }}>Đã lưu mã, tiếp tục</button>
        </section> : challenge ? <form onSubmit={verifyMFA} className="staff-form" aria-busy={submitting}>
          <h2>Xác thực tài khoản nền tảng</h2>
          {secret && <><p>Thêm khóa này vào ứng dụng xác thực, rồi nhập mã hiện tại.</p><code style={{ overflowWrap: 'anywhere' }}>{secret}</code></>}
          <label htmlFor="mfa-code" className="staff-label">{recovery ? 'Mã khôi phục' : 'Mã xác thực'}</label>
          <input id="mfa-code" className="staff-input" value={code} onChange={e => setCode(e.target.value)} autoComplete="one-time-code" required minLength={6} maxLength={100} disabled={submitting} />
          {!secret && <label><input type="checkbox" checked={recovery} onChange={e => { setRecovery(e.target.checked); setCode(''); }} /> Dùng mã khôi phục</label>}
          <button className="staff-btn staff-btn-primary" type="submit" disabled={submitting}>{submitting ? 'Đang xác thực…' : 'Xác thực'}</button>
          <button className="staff-btn staff-btn-secondary" type="button" onClick={() => { setChallenge(null); setSecret(''); setCode(''); setError(null); }}>Đăng nhập lại</button>
        </form> : <form onSubmit={handleSubmit} className="staff-form">
          <div className="staff-form-group">
            <label htmlFor="staff-username" className="staff-label">
              Email hoặc tên đăng nhập
            </label>
            <input
              id="staff-username"
              type="text"
              name="username"
              autoComplete="username"
              required
              maxLength={254}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              disabled={submitting}
              className="staff-input"
              placeholder="Nhập tên đăng nhập"
            />
          </div>

          <div className="staff-form-group">
            <label htmlFor="staff-password" className="staff-label">
              Mật khẩu
            </label>
            <input
              id="staff-password"
              type="password"
              name="password"
              autoComplete="current-password"
              required
              maxLength={200}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={submitting}
              className="staff-input"
              placeholder="Nhập mật khẩu"
            />
          </div>

          <div style={{ marginTop: "24px" }}>
            <button
              type="submit"
              disabled={submitting}
              className="staff-btn staff-btn-primary"
              style={{ width: "100%", justifyContent: "center" }}
            >
              {submitting ? "Đang đăng nhập…" : "Đăng nhập"}
            </button>
          </div>
        </form>}

        {!challenge && !codes && demoAccounts.length > 0 && <section aria-labelledby="demo-login-title" style={{ marginTop: 24 }}>
          <h2 id="demo-login-title" style={{ fontSize: 16 }}>Dùng thử không cần tài khoản</h2>
          <p className="staff-login-subtitle">Chọn tài khoản để vào HomeMatch và xem hướng dẫn. Các tài khoản dùng chung dữ liệu.</p>
          <div style={{ display: 'grid', gap: 8 }}>
            {demoAccounts.map(account => <button key={account.key} type="button" className="staff-btn staff-btn-secondary" disabled={submitting} onClick={() => loginDemo(account.key)}>
              Demo · {account.label}
            </button>)}
          </div>
        </section>}

        <p><Link href="/staff/recovery">Quên mật khẩu?</Link></p>

        <div style={{ marginTop: "24px", textAlign: "center" }}>
          <Link
            href="/"
            style={{
              fontSize: "13px",
              color: "var(--staff-text-muted)",
              textDecoration: "none",
            }}
          >
            ← Về trang chủ
          </Link>
        </div>
      </div>
    </div>
  );
}
