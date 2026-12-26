"use client";

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '../lib/api';
export const number = v => v == null ? 'Chưa đo' : new Intl.NumberFormat('vi-VN', {
  maximumFractionDigits: 6
}).format(v);
export const date = v => v ? new Date(v).toLocaleString('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh'
}) : 'Chưa có';
export const cost = (v, currency) => v == null ? 'Chưa đủ bằng chứng' : `${number(v / 1000000)} ${currency}`;
export const vnd = v => `${number(v)} ₫`;
export const stateLabels = {
  ACTIVE: 'Đang hoạt động',
  PROVISIONING: 'Đang thiết lập',
  SUSPENDED: 'Tạm dừng',
  CLOSING: 'Đang đóng',
  DELETED: 'Đã xóa',
  DISABLED: 'Đã khóa',
  REVOKED: 'Đã thu hồi',
  OPEN: 'Chờ thanh toán',
  PAID: 'Đã thanh toán',
  REVIEW: 'Cần kiểm tra',
  COMPLETED: 'Hoàn thành',
  FAILED: 'Thất bại',
  UNKNOWN: 'Chưa xác định',
  OWNER: 'Chủ đại lý',
  ADMIN: 'Quản trị viên',
  SALE: 'Chuyên viên',
  TENANT: 'Đại lý chi trả',
  PLATFORM: 'Nền tảng chi trả',
  INTERNAL: 'Nội bộ',
  SANDBOX: 'Môi trường thử nghiệm'
};
export const label = v => stateLabels[v] || v;
export function Badge({
  value
}) {
  return <span className={`pc-badge pc-${String(value).toLowerCase()}`}>{label(value)}</span>;
}
export function useConsoleResource(path) {
  const [data, setData] = useState(null),
    [error, setError] = useState(null),
    [loading, setLoading] = useState(true),
    [revision, setRevision] = useState(0);
  const lastPath = useRef(path);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    if (lastPath.current !== path) {
      setData(null);
      lastPath.current = path;
    }
    setLoading(true);
    setError(null);
    if (!path) {
      setLoading(false);
      setData(null);
      return;
    }
    api(path, 'GET', undefined, undefined, undefined, {
      signal: controller.signal
    }).then(r => {
      if (active) setData(r);
    }).catch(e => {
      if (active) {
        setError(e);
        if ([401, 403].includes(e.status)) setData(null);
      }
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => {
      active = false;
      controller.abort();
    };
  }, [path, revision]);
  // Never show a response belonging to the previous scope, even before effects run.
  return {
    data: lastPath.current === path ? data : null,
    error: lastPath.current === path ? error : null,
    loading: lastPath.current !== path || loading,
    reload: () => setRevision(v => v + 1)
  };
}
export function LoadState({
  resource
}) {
  return <>{resource.loading && <p role="status" className="pc-muted">Đang cập nhật dữ liệu…</p>}{resource.error && <div role="alert" className="pc-error"><p>{resource.error.status === 403 ? 'Quyền vận hành hoặc MFA đã hết hiệu lực. Xác thực lại để tiếp tục.' : resource.error.message}</p>{[401, 403].includes(resource.error.status) ? <Link href="/staff/login">Xác thực MFA</Link> : <button onClick={resource.reload}>Thử tải lại</button>}</div>}</>;
}
export function Heading({
  title,
  description,
  children
}) {
  return <header className="pc-heading"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>{children && <div className="pc-actions">{children}</div>}</header>;
}
export function Panel({
  title,
  children
}) {
  return <section className="pc-section"><h2>{title}</h2>{children}</section>;
}
export function Empty({
  children
}) {
  return <p className="pc-empty">{children || 'Chưa có dữ liệu trong phạm vi này.'}</p>;
}
export function Rows({
  headers,
  children
}) {
  return <div className="pc-table"><table><thead><tr>{headers.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}
export function Pager({
  data,
  onPage
}) {
  return <div className="pc-pagination"><span>{number(data.total)} bản ghi · Trang {data.page + 1}</span><button disabled={data.page === 0} onClick={() => onPage(data.page - 1)}>Trang trước</button><button disabled={(data.page + 1) * 50 >= data.total} onClick={() => onPage(data.page + 1)}>Trang sau</button></div>;
}
export function ReviewForm({title, description, fields, path, method = 'POST', build = v => v, onDone, submitLabel = 'Lưu thay đổi'}) {
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [result, setResult] = useState(null);
  const lock = useRef(false);
  async function submit(e) {
    e.preventDefault();
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      const body = build(Object.fromEntries(new FormData(e.currentTarget)));
      const r = await api(typeof path === 'function' ? path(body) : path, method, body);
      setResult(r);
      onDone?.(r);
    } catch (err) {
      setError(err.message);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return <section className="pc-task"><h2>{title}</h2>{description && <p className="pc-muted">{description}</p>}{error && <p role="alert" className="pc-error">{error}</p>}
    {result ? <div role="status"><p>Đã ghi nhận thành công.</p>{result.id && <p>Mã bản ghi: <code>{result.id}</code></p>}<button onClick={() => setResult(null)}>Thực hiện thao tác khác</button></div> : <form onSubmit={submit}>
 <div className="pc-fields">{fields.map(f => <label key={f.name}>{f.label}{f.type === 'select' ? <select name={f.name} defaultValue={f.value || ''} required={f.required !== false}>{f.options.map(o => <option key={Array.isArray(o) ? o[0] : o} value={Array.isArray(o) ? o[0] : o}>{Array.isArray(o) ? o[1] : label(o)}</option>)}</select> : f.type === 'checkbox' ? <input name={f.name} type="checkbox" defaultChecked={f.value} required={f.required} /> : f.type === 'textarea' ? <textarea name={f.name} defaultValue={f.value || ''} required={f.required !== false} maxLength={f.maxLength || 500} /> : <input name={f.name} type={f.type || 'text'} defaultValue={f.value ?? ''} required={f.required !== false} min={f.min} max={f.max} step={f.step} pattern={f.pattern} maxLength={f.maxLength || 300} />} {f.hint && <small>{f.hint}</small>}</label>)}</div><button className="pc-primary" disabled={busy}>{busy ? 'Đang lưu…' : submitLabel}</button></form>}
  </section>;
}
export const reasonField = {
  name: 'reason',
  label: 'Lý do thay đổi',
  type: 'textarea'
};
export const evidenceField = {
  name: 'evidence_reference',
  label: 'Tham chiếu bằng chứng'
};
export function CostTable({
  items = []
}) {
  return items.length ? <Rows headers={['Bên chi trả / tiền tệ', 'Lượt gọi', 'Chưa đo đủ', 'Tokens vào / ra', 'Chi phí đo được']}>{items.map((r, i) => <tr key={i}><td>{label(r.payer)} · {r.currency}</td><td>{number(r.attempts)}</td><td>{number(r.unknown_attempts)}</td><td>{number(r.input_tokens)} / {number(r.output_tokens)}</td><td>{cost(r.measured_microunits, r.currency)}</td></tr>)}</Rows> : <Empty>Chưa có bằng chứng gọi nhà cung cấp.</Empty>;
}
