"use client";

import { useId, useState } from 'react';
import { date, Empty, LoadState, number, Rows, useConsoleResource } from './PlatformUI';

export const periods = [['day', 'Ngày'], ['week', 'Tuần'], ['month', 'Tháng']];
export function PeriodPicker({ value, onChange }) {
  return <div className="pc-period" role="group" aria-label="Khoảng thời gian báo cáo">{periods.map(([key, title]) => <button type="button" key={key} aria-pressed={value === key} onClick={() => onChange(key)}>{title}</button>)}</div>;
}

export function ChartPanel({ title, path, timed = true, children }) {
  const id = useId(), [period, setPeriod] = useState('month');
  const resource = useConsoleResource(path + (timed ? `${path.includes('?') ? '&' : '?'}period=${period}` : ''));
  return <section className="pc-section pc-chart-panel" role="region" aria-labelledby={id} aria-busy={resource.loading}>
    <div className="pc-chart-heading"><h2 id={id}>{title}</h2><button type="button" onClick={resource.reload} disabled={resource.loading} aria-label={`Làm mới ${title.toLowerCase()}`}>Làm mới</button></div>
    {timed && <PeriodPicker value={period} onChange={setPeriod} />}
    <LoadState resource={{...resource, loading: false}} />
    <div className="pc-chart-body">{resource.loading ? <div className="pc-chart-loading" role="status"><svg className="pc-spinner" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 3a9 9 0 0 1 9 9" /></svg><span>Đang cập nhật biểu đồ…</span></div> : resource.data && <>
      {timed && <p className="pc-muted pc-chart-range">{date(resource.data.from_time)} → {date(resource.data.server_time)}</p>}
      {children(resource.data, period)}
    </>}</div>
  </section>;
}

export function bucketLabel(value, hourly = false) {
  return new Date(value.length === 10 ? value + 'T00:00:00+07:00' : value).toLocaleString('vi-VN', {
    timeZone: 'Asia/Ho_Chi_Minh', ...(hourly ? { hour: '2-digit', minute: '2-digit' } : { day: '2-digit', month: '2-digit' })
  });
}

// SVG keeps a small, bounded report dependency-free; the table exposes every value.
export function ReportChart({ items, xLabel, yLabel, description }) {
  const id = useId();
  if (!items?.length) return <Empty>Chưa có dữ liệu trong kỳ này.</Empty>;
  const width = 760, height = 250, left = 60, right = 18, top = 24, bottom = 44;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const maximum = Math.max(...items.map(item => item.value), 1);
  const step = Math.max(1, Math.ceil(maximum / 4)), upper = step * 4;
  const slot = plotWidth / items.length, barWidth = Math.min(38, slot * .6);
  const stride = Math.max(1, Math.ceil(items.length / 8));
  return <figure className="pc-report-chart">
    <p className="pc-axis-label">Trục dọc: {yLabel}</p>
    <div className="pc-chart-scroll"><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-labelledby={id}>
      <title id={id}>{description || `${yLabel} theo ${xLabel.toLowerCase()}`}. Trục ngang: {xLabel}. Trục dọc: {yLabel}. Bảng dữ liệu bên dưới.</title>
      {Array.from({ length: 5 }, (_, index) => {
        const value = index * step, y = top + plotHeight * (1 - value / upper);
        return <g key={index}><line x1={left} x2={width - right} y1={y} y2={y} className="pc-grid-line" /><text x={left - 10} y={y + 4} textAnchor="end">{number(value)}</text></g>;
      })}
      <line x1={left} x2={left} y1={top} y2={height - bottom} className="pc-axis-line" />
      <line x1={left} x2={width - right} y1={height - bottom} y2={height - bottom} className="pc-axis-line" />
      {items.map((item, index) => {
        const x = left + slot * (index + .5), barHeight = item.value / upper * plotHeight;
        return <g key={`${item.label}:${index}`}><rect x={x - barWidth / 2} y={height - bottom - barHeight} width={barWidth} height={barHeight} rx="2"><title>{item.label}: {number(item.value)} {yLabel.toLowerCase()}</title></rect>{(index % stride === 0 || index === items.length - 1) && <text x={x} y={height - bottom + 22} textAnchor="middle">{item.label}</text>}</g>;
      })}
    </svg></div>
    <figcaption>Trục ngang: {xLabel}</figcaption>
    {items.every(item => item.value === 0) && <p className="pc-muted">Chưa ghi nhận hoạt động trong kỳ này.</p>}
    <details><summary>Xem bảng dữ liệu · {yLabel.toLowerCase()}</summary><Rows headers={[xLabel, yLabel]}>{items.map((item, index) => <tr key={index}><td>{item.label}</td><td>{number(item.value)}</td></tr>)}</Rows></details>
  </figure>;
}
