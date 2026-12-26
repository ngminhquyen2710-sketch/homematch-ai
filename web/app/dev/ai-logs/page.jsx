"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import DevShell from "../../../components/DevShell";
import { api } from "../../../lib/api";
import { dateTime, percentage } from "../../../lib/ai-operations";
import styles from "../../../components/AiOperations.module.css";

function DataTable({ columns, rows, empty = "Chưa có dữ liệu trong khoảng thời gian này." }) {
  if (!rows?.length) return <p className={styles.empty}>{empty}</p>;
  return <div className={styles.tableWrap}><table className={styles.table}><thead><tr>
    {columns.map(c => <th key={c.key} scope="col">{c.label}</th>)}</tr></thead><tbody>
    {rows.map((row, i) => <tr key={row.id || i}>{columns.map(c => <td key={c.key}>
      {c.render ? c.render(row) : typeof row[c.key] === "object" ? JSON.stringify(row[c.key]) : String(row[c.key] ?? "—")}
    </td>)}</tr>)}</tbody></table></div>;
}
const stamp = key => ({ key, label: "Thời gian", render: row => dateTime(row[key]) });
const duration = value => value == null ? "—" : `${Math.round(value)} ms`;

function Workspace() {
  const [scopes, setScopes] = useState(null);
  const [tenantId, setTenantId] = useState('');
  useEffect(() => {
    let active = true;
    api('/dev/ai/scopes').then(value => { if (active) { setScopes(value); setTenantId(new URLSearchParams(window.location.search).get('tenant_id') || ''); } })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, []);
  const [tab, setTab] = useState("overview");
  const [filters, setFilters] = useState({ days: "7", service: "", outcome: "", model: "", trace_id: "" });
  const [applied, setApplied] = useState(filters);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [paused, setPaused] = useState(false);
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [cursor, setCursor] = useState(null);
  const [offset, setOffset] = useState(0);
  const [selectedSpan, setSelectedSpan] = useState(null);
  const sequence = useRef(0);
  const detailSequence = useRef(0);
  const exportController = useRef(null);
  const params = useCallback(() => {
    const query = new URLSearchParams({ from_time: new Date(Date.now() - Number(applied.days) * 86400000).toISOString() });
    if (scopes?.tenant_mode && tenantId) query.set("tenant_id", tenantId);
    if (tab === "overview" || tab === "traces") {
      ["service", "outcome", "model"].forEach(k => { if (applied[k]) query.set(k, applied[k]); });
    }
    if (tab === "traces") {
      if (applied.trace_id) query.set("trace_id", applied.trace_id);
      if (cursor) query.set("cursor", cursor);
    }
    if ((tab === "events" || tab === "feedback") && offset) query.set("offset", String(offset));
    return query;
  }, [applied, tab, cursor, offset, scopes, tenantId]);
  const load = useCallback(async () => {
    if (!scopes || (scopes.tenant_mode && !tenantId)) return;
    const id = ++sequence.current; setLoading(true); setError("");
    try {
      const result = await api(`/dev/ai/${tab}?${params()}`);
      if (id === sequence.current) setData(result);
    } catch (err) { if (id === sequence.current) { setData(null); setError(err.message); } }
    finally { if (id === sequence.current) setLoading(false); }
  }, [params, tab, scopes, tenantId]);
  useEffect(() => {
    load(); const timer = setInterval(() => { if (!paused && !document.hidden && !detail) load(); }, 30000);
    return () => { clearInterval(timer); sequence.current++; };
  }, [load, paused, detail]);
  useEffect(() => () => { detailSequence.current++; exportController.current?.abort(); }, []);
  async function openTrace(id) {
    const generation = ++detailSequence.current; setDetailLoading(true); setSelectedSpan(null);
    try {
      const result = await api(`/dev/ai/traces/${encodeURIComponent(id)}${scopes?.tenant_mode ? `?tenant_id=${encodeURIComponent(tenantId)}` : ""}`);
      if (generation !== detailSequence.current) return;
      setDetail(result); window.history.replaceState(null, "", `/dev/ai-logs?trace=${encodeURIComponent(id)}${tenantId ? `&tenant_id=${encodeURIComponent(tenantId)}` : ""}`);
    } catch (err) { if (generation === detailSequence.current) setError(err.message); }
    finally { if (generation === detailSequence.current) setDetailLoading(false); }
  }
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("trace");
    if (scopes && (!scopes.tenant_mode || tenantId) && id && /^[a-f0-9]{32}$/.test(id)) openTrace(id);
  }, [scopes, tenantId]);
  function closeTrace() { detailSequence.current++; setDetail(null); setDetailLoading(false); window.history.replaceState(null, "", tenantId ? `/dev/ai-logs?tenant_id=${encodeURIComponent(tenantId)}` : "/dev/ai-logs"); }
  async function exportRows(format) {
    exportController.current?.abort();
    const controller = new AbortController(); exportController.current = controller;
    if (!scopes || (scopes.tenant_mode && !tenantId)) return;
    setError("");
    let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;controller.abort();},30000);
    try {
      const response = await fetch(`/api/hm/dev/ai/export${scopes?.tenant_mode ? `?tenant_id=${encodeURIComponent(tenantId)}` : ""}`, { method: "POST", credentials: "same-origin", cache: "no-store",
        signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-HomeMatch": "1" },
        body: JSON.stringify({ dataset: tab === "traces" ? "traces" : tab === "feedback" ? "feedback" : "events", format,
          from_time: new Date(Date.now() - Number(applied.days) * 86400000).toISOString() }) });
      if (!response.ok) throw new Error("Không xuất được dữ liệu. Kiểm tra phiên và thử lại.");
      const blob = await response.blob(); const url = URL.createObjectURL(blob);
      if (controller.signal.aborted) { URL.revokeObjectURL(url); return; }
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = `ai-${tab}.${format}`; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) { if (timedOut) setError("Xuất dữ liệu quá lâu. Thử lại khi kết nối ổn định."); else if (!controller.signal.aborted) setError(err.message); }
    finally { clearTimeout(timer); }
  }
  const traceColumns = [stamp("started_at"), { key: "operation", label: "Operation" }, { key: "service", label: "Service" },
    { key: "outcome", label: "Outcome" }, { key: "duration_ms", label: "Duration", render: r => duration(r.duration_ms) },
    { key: "provider_attempts", label: "Attempts" }, { key: "id", label: "Trace", render: r => <button className={styles.link} onClick={() => openTrace(r.id)}>{r.id.slice(0, 12)}…</button> }];
  return <>
    {scopes?.tenant_mode && <section className={styles.panel}><label htmlFor="diagnostic-agency">Đại lý chẩn đoán</label>
      <select id="diagnostic-agency" value={tenantId} onChange={event => {
        sequence.current++; detailSequence.current++; exportController.current?.abort();
        setData(null); setDetail(null); setDetailLoading(false); setSelectedSpan(null); setCursor(null); setOffset(0);
        setTenantId(event.target.value);
        window.history.replaceState(null, '', `/dev/ai-logs?tenant_id=${encodeURIComponent(event.target.value)}`);
      }}><option value="">Chọn đại lý…</option>{scopes.items.map(item => <option key={item.id} value={item.id}>{item.name} · {item.environment}</option>)}</select>
      <p>Quyền DEV chỉ cho phép đọc dữ liệu chẩn đoán trong đại lý đã chọn, trong thời hạn lưu trữ.</p>
    </section>}
    <h1 className={styles.title}>AI Logs &amp; Traces</h1>
    <p className={styles.subtitle}>Theo dõi thực thi, hành vi và phản hồi · Dữ liệu đã được lọc thông tin riêng tư · Chỉ đọc</p>
    <section className={styles.panel} aria-label="Bộ lọc dữ liệu"><form className={styles.filters} onSubmit={e => { e.preventDefault(); setApplied({ ...filters }); setCursor(null); setOffset(0); setData(null); }}>
      <label>Khoảng thời gian<select value={filters.days} onChange={e => setFilters({ ...filters, days: e.target.value })}>
        <option value="1">24 giờ</option><option value="7">7 ngày</option><option value="30">30 ngày</option><option value="90">90 ngày</option></select></label>
      <label>Service<select value={filters.service} onChange={e => setFilters({ ...filters, service: e.target.value })}>
        <option value="">Tất cả</option><option>main-api</option><option>sale-ai</option></select></label>
      <label>Outcome<select value={filters.outcome} onChange={e => setFilters({ ...filters, outcome: e.target.value })}>
        <option value="">Tất cả</option>{["COMPLETED", "ERROR", "MANUAL", "REJECTED", "RUNNING", "INCOMPLETE"].map(x => <option key={x}>{x}</option>)}</select></label>
      <label>Model<input value={filters.model} maxLength={100} onChange={e => setFilters({ ...filters, model: e.target.value })} placeholder="Tên model chính xác" /></label>
      <label>Trace ID<input value={filters.trace_id} maxLength={64} onChange={e => setFilters({ ...filters, trace_id: e.target.value })} placeholder="Tìm theo ID" /></label>
      <button className={styles.button}>Áp dụng</button>
    </form></section>
    <div className={styles.actions}>
      <button className={`${styles.button} ${styles.secondary}`} onClick={load} disabled={loading || !scopes || (scopes.tenant_mode && !tenantId)}>Làm mới</button>
      <button className={`${styles.button} ${styles.secondary}`} aria-pressed={paused} onClick={() => setPaused(!paused)}>{paused ? "Tiếp tục tự làm mới" : "Tạm dừng tự làm mới"}</button>
      {data?.freshness && <small>Cập nhật: {dateTime(data.freshness)}</small>}
    </div>
    <nav className={styles.tabs} aria-label="Chẩn đoán AI">{[["overview", "Tổng quan"], ["traces", "Traces"], ["events", "Tương tác"], ["feedback", "Phản hồi"], ["errors", "Lỗi"]].map(([key, label]) =>
      <button key={key} className={styles.tab} aria-pressed={tab === key} onClick={() => { setTab(key); setData(null); setCursor(null); setOffset(0); }}>{label}</button>)}</nav>
    {error && <div role="alert" className={styles.error}>{error}</div>}
    {loading && <p role="status">Đang tải dữ liệu…</p>}
    {detailLoading && <p role="status">Đang tải trace…</p>}
    {detail && <section className={styles.panel} aria-label="Chi tiết trace">
      <div className={styles.actions}><h2>Trace · {detail.trace.operation}</h2><button className={`${styles.button} ${styles.secondary}`} onClick={closeTrace}>Đóng trace</button></div>
      <p className={styles.code}>{detail.trace.id} · {detail.trace.environment} · Deployment {detail.trace.deployment}</p>
      <p>{detail.trace.outcome} · {duration(detail.trace.duration_ms)} · {dateTime(detail.trace.started_at)}</p>
      <p className={styles.notice}>Ảnh chụp thực thi cố định. Nội dung có thể được che hoặc hết hạn; trace không chứa suy nghĩ nội bộ của model.</p>
      <DataTable rows={detail.spans} columns={[
        { key: "operation", label: "Span", render: r => <button className={styles.link} onClick={() => setSelectedSpan(r)}>{r.parent_id ? "↳ " : ""}{r.operation}</button> },
        { key: "service", label: "Service" }, { key: "outcome", label: "Outcome" },
        { key: "duration_ms", label: "Timeline", render: r => <div className={styles.waterfall}>{duration(r.duration_ms)}<div className={styles.bar} style={{ width: `${Math.min(100, Math.max(1, r.duration_ms / Math.max(1, detail.trace.duration_ms) * 100))}%` }} /></div> },
        { key: "parent_id", label: "Parent span" }]} />
      <details open={!!selectedSpan}><summary>{selectedSpan ? `Payload · ${selectedSpan.operation}` : "Input / Output"}</summary>
        <pre className={styles.payload}>{JSON.stringify(selectedSpan?.attributes || detail.trace.attributes, null, 2)}</pre></details>
      <h3>Provider attempts</h3><DataTable rows={detail.attempts} columns={[{ key: "model", label: "Model" }, { key: "state", label: "State" },
        { key: "settings_version", label: "Config version" }, { key: "input_tokens", label: "Input tokens" }, { key: "output_tokens", label: "Output tokens" }]} />
      <h3>Phản hồi liên quan</h3><DataTable rows={detail.feedback} columns={[{ key: "helpful", label: "Helpful" }, { key: "reason", label: "Reason" }, { key: "comment", label: "Comment" }]} />
    </section>}
    {data && tab === "overview" && <>
      <dl className={styles.grid}>{[["Runs", data.counts.runs], ["Error rate", percentage(data.metrics.error_rate)], ["Fallback rate", percentage(data.metrics.fallback_rate)],
        ["P50 latency", duration(data.counts.p50_ms)], ["P95 latency", duration(data.counts.p95_ms)], ["Provider attempts", data.attempts.attempts],
        ["Helpfulness", percentage(data.metrics.helpfulness)], ["Recommendation CTR", percentage(data.metrics.recommendation_ctr)]].map(([label, value]) =>
          <div className={styles.stat} key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      <section className={styles.panel}><h2>Chất lượng &amp; độ phủ</h2>
        <DataTable rows={Object.entries(data.metrics).map(([name, metric]) => ({ name, ...metric }))} columns={[
          { key: "name", label: "Metric" }, { key: "value", label: "Rate", render: r => percentage(r) }, { key: "numerator", label: "Numerator" }, { key: "denominator", label: "Denominator" }]} />
        <p className={styles.notice}>Không có mẫu được hiển thị bằng “—”. Click phản ánh tương tác, không chứng minh chất lượng. Chi phí chưa có nguồn giá đã kiểm chứng.</p>
        <p>Input tokens: {data.attempts.input_tokens ?? "Chưa có dữ liệu"} · Output tokens: {data.attempts.output_tokens ?? "Chưa có dữ liệu"} · Token coverage: {data.attempts.token_coverage}/{data.attempts.attempts}</p>
        <p>Incomplete runs: {data.counts.incomplete} · Collector: {data.collection.collection} · Pending: {data.collection.pending} · Dropped/failed: {data.collection.dropped}/{data.collection.failed}</p>
        <small>Tương tác và phản hồi dùng dữ liệu sản phẩm trong phạm vi đại lý đã chọn (hoặc hệ thống legacy) và khoảng thời gian; bộ lọc service/model chỉ áp dụng cho traces.</small>
      </section><section className={styles.panel}><h2>Runs theo ngày</h2><DataTable rows={data.trend} columns={[{ key: "day", label: "Ngày (UTC+7)" }, { key: "runs", label: "Runs" }, { key: "errors", label: "Errors" }]} /></section>
    </>}
    {data && tab !== "overview" && <section className={styles.panel}>
      {["traces", "events", "feedback"].includes(tab) && <div className={styles.actions} style={{ marginBottom: 16 }}>
        <button className={`${styles.button} ${styles.secondary}`} onClick={() => exportRows("jsonl")}>Xuất JSONL</button>
        <button className={`${styles.button} ${styles.secondary}`} onClick={() => exportRows("csv")}>Xuất CSV</button>
        <small>Tối đa 10.000 bản ghi · Xuất theo khoảng thời gian, toàn bộ service · Đã lọc dữ liệu riêng tư</small></div>}
      {tab === "traces" && <DataTable rows={data.items} columns={traceColumns} empty="Chưa có trace. Các lần chạy AI mới sẽ xuất hiện sau khi dịch vụ được cập nhật." />}
      {tab === "events" && <DataTable rows={data.items} columns={[stamp("received_at"), { key: "name", label: "Event" }, { key: "source", label: "Source" }, { key: "actor_role", label: "Role" }, { key: "publication_id", label: "Release" }, { key: "unit_id", label: "Unit" }, { key: "displayed_rank", label: "Rank" }]} />}
      {tab === "feedback" && <DataTable rows={data.items} columns={[stamp("updated_at"), { key: "target_type", label: "Target" }, { key: "target_id", label: "Output ID" }, { key: "actor_role", label: "Role" }, { key: "helpful", label: "Helpful", render: r => r.helpful ? "Hữu ích" : "Chưa hữu ích" }, { key: "reason", label: "Reason" }, { key: "comment", label: "Comment" }]} />}
      {tab === "errors" && <DataTable rows={data.items} columns={[{ key: "service", label: "Service" }, { key: "operation", label: "Operation" }, { key: "error_category", label: "Category" }, { key: "occurrences", label: "Count" }, stamp("last_seen"), { key: "example_trace", label: "Example", render: r => <button className={styles.link} onClick={() => openTrace(r.example_trace)}>Mở trace</button> }]} />}
      <div className={styles.pagination}>{(cursor || offset > 0) && <button className={`${styles.button} ${styles.secondary}`} onClick={() => { setCursor(null); setOffset(0); }}>Trang đầu</button>}
        {tab === "traces" && data.next_cursor && <button className={styles.button} onClick={() => setCursor(data.next_cursor)}>Trang tiếp</button>}
        {["events", "feedback"].includes(tab) && data.items.length === 50 && offset < 10000 && <button className={styles.button} onClick={() => setOffset(offset + 50)}>Trang tiếp</button>}</div>
    </section>}
  </>;
}
export default function Page() { return <DevShell><Workspace /></DevShell>; }
