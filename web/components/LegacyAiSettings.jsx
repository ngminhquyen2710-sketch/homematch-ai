"use client";
import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { dateTime } from "../lib/ai-operations";
import styles from "./AiOperations.module.css";

export default function LegacyAiSettings() {
  const [config, setConfig] = useState(null);
  const [summary, setSummary] = useState(null);
  const [history, setHistory] = useState([]);
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [saving, setSaving] = useState(false);
  const load = useCallback(async () => {
    setError("");
    try {
      const [settings, usage, changes] = await Promise.all([api("/staff/ai/settings"), api("/staff/ai/summary"), api("/staff/ai/settings/history")]);
      setConfig(settings); setSummary(usage); setHistory(changes.items); setDraft(settings.settings);
    } catch (err) { setError(err.message); }
  }, []);
  useEffect(() => { load(); }, [load]);
  async function save(event) {
    event.preventDefault(); setSaving(true); setError(""); setSuccess("");
    try {
      const result = await api("/staff/ai/settings", "PATCH", { version: config.settings.version,
        assistance_enabled: draft.assistance_enabled, daily_call_limit: Number(draft.daily_call_limit) });
      setConfig(result); setDraft(result.settings); setSuccess("Đã lưu. Các lần gọi AI mới dùng cài đặt này; yêu cầu đã gửi có thể hoàn tất.");
      const [usage, changes] = await Promise.all([api("/staff/ai/summary"), api("/staff/ai/settings/history")]);
      setSummary(usage); setHistory(changes.items);
    } catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  const dirty = config && (draft.assistance_enabled !== config.settings.assistance_enabled || Number(draft.daily_call_limit) !== config.settings.daily_call_limit);
  return <>
    <h1 className="staff-page-title">AI Assistant</h1>
    <p className={styles.subtitle}>Quản lý hoạt động và mức sử dụng AI của doanh nghiệp. Chuyên viên tiếp tục kiểm duyệt trước khi gửi khách.</p>
    {error && <div className={styles.error} role="alert">{error} <button className={styles.link} onClick={load}>Tải lại cài đặt</button></div>}
    {success && <p role="status" className={styles.success}>{success}</p>}
    {!config && !error && <p role="status">Đang tải cài đặt…</p>}
    {summary && <dl className={styles.grid}>{[["Trạng thái", summary.status], ["Calls hôm nay", summary.usage.attempts],
      ["Allowance còn lại", summary.usage.remaining], ["Thành công", summary.usage.succeeded], ["Lỗi", summary.usage.failed]].map(([label, value]) =>
        <div className={styles.stat} key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
    {config && <section className={styles.panel}><h2>Cài đặt hoạt động</h2><form className={styles.form} onSubmit={save}>
      <label className={styles.toggle}><input type="checkbox" checked={draft.assistance_enabled} onChange={e => { setDraft({ ...draft, assistance_enabled: e.target.checked }); setSuccess(""); }} />Bật trợ lý AI</label>
      <label>Giới hạn calls mỗi ngày<input type="number" min="0" max={config.operator_ceiling} step="1" required value={draft.daily_call_limit}
        onChange={e => { setDraft({ ...draft, daily_call_limit: e.target.value }); setSuccess(""); }} /></label>
      <small>Mỗi lần gọi provider, kể cả retry và embedding, tính một call. 0 chặn các lần gọi mới. Đây là giới hạn hoạt động, chưa phải chi phí tiền tệ.</small>
      <div className={styles.notice}>{draft.assistance_enabled && Number(draft.daily_call_limit) > 0
        ? "AI được phép xử lý trong giới hạn chung cho cả hai dịch vụ."
        : "Sau khi lưu, không gửi thêm yêu cầu tới provider. Chuyên viên vẫn có thể tư vấn và nhập tiêu chí thủ công."}</div>
      <div className={styles.actions}><button className={styles.button} disabled={saving || !dirty}>{saving ? "Đang lưu…" : "Lưu cài đặt"}</button>
        <button type="button" className={`${styles.button} ${styles.secondary}`} disabled={saving} onClick={() => { setDraft(config.settings); setError(""); }}>Hủy thay đổi</button></div>
      <small>Version {config.settings.version} · Cập nhật {dateTime(config.settings.updated_at)}</small>
    </form></section>}
    {summary && <section className={styles.panel}><h2>Mức sử dụng &amp; tình trạng</h2>
      <p>Ngày hạn mức: {summary.usage.day} · Đặt lại: {dateTime(summary.usage.reset_at)} (UTC+7)</p>
      <p>Calls chưa rõ kết quả: {summary.usage.uncertain} · Hạn mức cũ đã giữ: {summary.usage.legacy_reserved}</p>
      <p className={styles.notice}>Trạng thái dịch vụ dựa trên lần chạy gần nhất; “UNKNOWN” nghĩa là chưa có kiểm chứng mới về provider.</p>
      <div className={styles.tableWrap}><table className={styles.table}><thead><tr><th>Service</th><th>Kết quả gần nhất</th><th>Thời điểm</th></tr></thead><tbody>
        {summary.services.map(s => <tr key={s.service}><td>{s.service}</td><td>{s.outcome} {s.error_category || ""}</td><td>{dateTime(s.finished_at)}</td></tr>)}</tbody></table></div>
      <h3>7 ngày gần nhất</h3><div className={styles.tableWrap}><table className={styles.table}><thead><tr><th>Ngày</th><th>Runs</th><th>Lỗi</th></tr></thead><tbody>
        {summary.trend.map(r => <tr key={r.day}><td>{r.day}</td><td>{r.runs}</td><td>{r.errors}</td></tr>)}</tbody></table></div>
    </section>}
    <section className={styles.panel}><h2>Lịch sử cài đặt</h2>{!history.length ? <p>Chưa có thay đổi.</p> :
      <div className={styles.tableWrap}><table className={styles.table}><thead><tr><th>Thời điểm</th><th>Người thay đổi</th><th>Trước</th><th>Sau</th></tr></thead><tbody>
        {history.map(r => <tr key={r.id}><td>{dateTime(r.created_at)}</td><td>{r.actor}</td><td>{JSON.stringify(r.detail.previous)}</td><td>{JSON.stringify(r.detail.current)}</td></tr>)}</tbody></table></div>}</section>
  </>;
}
