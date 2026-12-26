"use client";

import { useEffect, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import AiTraceExplorer from './AiTraceExplorer';
import PlatformAgencyTasks from './PlatformAgencyTasks';
import { bucketLabel, ChartPanel, ReportChart } from './PlatformCharts';
import { Badge, CostTable, date, Empty, Heading, label, LoadState, number, Pager, Panel, reasonField, ReviewForm, Rows, useConsoleResource, cost } from './PlatformUI';
const consoleReasonField = {...reasonField, required: false};
function PolicySettings({
  policy,
  reload
}) {
  return <ReviewForm title="Models và chính sách được phê duyệt" path="/platform/ai-policy" method="PATCH" fields={[{
    name: 'models',
    label: 'Models được phép (mỗi dòng một model)',
    type: 'textarea',
    value: policy?.approved_models?.join('\n'),
    maxLength: 2000
  }, {
    name: 'presets',
    label: 'Presets được phép (mỗi dòng một preset)',
    type: 'textarea',
    value: policy?.approved_presets?.join('\n'),
    maxLength: 2000
  }, {
    name: 'max_input_characters',
    label: 'Giới hạn đầu vào (ký tự)',
    type: 'number',
    min: 1,
    max: 64000,
    value: policy?.max_input_characters || 12000
  }, {
    name: 'automatic_allowed',
    label: 'Hỗ trợ thời gian thực',
    type: 'select',
    value: String(!!policy?.automatic_allowed),
    options: [['false', 'Chỉ phân tích theo yêu cầu'], ['true', 'Cho phép đại lý bật hỗ trợ thời gian thực']]
  }, {
    name: 'approval_reference',
    label: 'Tham chiếu phê duyệt'
  }, reasonField]} build={v => {
    const {
      models,
      presets,
      ...body
    } = v;
    return {
      ...body,
      version: policy?.version || 0,
      approved_models: models.split('\n').map(x => x.trim()).filter(Boolean),
      approved_presets: presets.split('\n').map(x => x.trim()).filter(Boolean),
      max_input_characters: Number(v.max_input_characters),
      automatic_allowed: v.automatic_allowed === 'true'
    };
  }} onDone={reload} />;
}
const sections = [['', 'Tổng quan'], ['setup', 'Thiết lập'], ['billing', 'Thanh toán'], ['ai', 'AI & ngân sách'], ['logs', 'Traces & logs'], ['members', 'Thành viên'], ['support', 'Hỗ trợ'], ['lifecycle', 'Vòng đời'], ['audit', 'Nhật ký']];
export default function PlatformWorkbench({
  view = 'overview',
  tenantId,
  section = ''
}) {
  if (tenantId) return <Agency tenantId={tenantId} section={section} />;
  return <main className="pc-main">{view === 'overview' ? <Overview /> : view === 'tenants' ? <Directory /> : view === 'new' ? <Provision /> : view === 'ai' ? <AiDashboard /> : view === 'ai-settings' ? <AiSettings /> : view === 'identities' ? <Identities /> : view === 'audit' ? <Audit /> : view === 'settings' ? <Settings /> : <Empty>Không có trang này.</Empty>}</main>;
}
function useFilters() {
  const params = useSearchParams(),
    router = useRouter(),
    path = usePathname();
  return {
    q: params.get('q') || '',
    page: Number(params.get('page') || 0),
    days: Number(params.get('days') || 30),
    state: params.get('state') || '',
    environment: params.get('environment') || '',
    set(values) {
      const p = new URLSearchParams(params);
      for (const [k, v] of Object.entries(values)) {
        if (v) p.set(k, String(v));else p.delete(k);
      }
      router.replace(`${path}?${p}`);
    }
  };
}
function Filter({
  filters,
  directory = false,
  period = false
}) {
  return <form className="pc-filter" key={`${filters.q}:${filters.days}:${filters.state}:${filters.environment}`} onSubmit={e => {
    e.preventDefault();
    filters.set({
      ...Object.fromEntries(new FormData(e.currentTarget)),
      page: 0
    });
  }}><label>Tìm kiếm<input name="q" defaultValue={filters.q} placeholder={directory ? 'Tên hoặc slug đại lý' : 'Tên, email hoặc nội dung nhật ký'} maxLength={200} /></label>{directory && <><label>Trạng thái<select name="state" defaultValue={filters.state}><option value="">Tất cả</option>{['ACTIVE', 'PROVISIONING', 'SUSPENDED', 'CLOSING', 'DELETED'].map(s => <option key={s} value={s}>{label(s)}</option>)}</select></label><label>Môi trường<select name="environment" defaultValue={filters.environment}><option value="">Tất cả</option><option>PRODUCTION</option><option>SANDBOX</option></select></label></>}{period && <label>Khoảng thời gian<select name="days" defaultValue={filters.days}>{[7, 30, 90].map(d => <option key={d} value={d}>{d} ngày gần nhất</option>)}</select></label>}<button className="pc-primary">Áp dụng bộ lọc</button></form>;
}
function Overview() {
  const r = useConsoleResource('/platform/console/overview?period=month');
  return <><Heading title="Tổng quan nền tảng" description="Trạng thái dịch vụ, đại lý và những việc cần bạn xử lý."><Link className="pc-primary" href="/platform/tenants">Quản lý đại lý</Link></Heading><LoadState resource={r} />{r.data && <><p className="pc-muted">Quan sát lúc {date(r.data.server_time)} · Bao gồm production, sandbox và đại lý nội bộ; không tính đại lý đã xóa.</p><Panel title="Hoạt động hiện tại"><dl className="pc-statline">{[['Đại lý đang hoạt động', r.data.tenants.active], ['Đang thiết lập', r.data.tenants.provisioning], ['Tạm dừng', r.data.tenants.suspended], ['Tài khoản hoạt động', r.data.identities], ['Thành viên hoạt động', r.data.memberships]].map(([name, v]) => <div key={name}><dt>{name}</dt><dd>{number(v)}</dd></div>)}</dl><p>{r.data.tenants.production} production · {r.data.tenants.sandbox} sandbox. Một tài khoản có thể thuộc nhiều đại lý.</p></Panel><Panel title="Khách hàng & lượt truy cập"><dl className="pc-statline">{[
    ['Lượt truy cập tháng này', r.data.website_activity?.in_period], ['Tổng lượt truy cập', r.data.website_activity?.total],
    ['Phiên tư vấn tháng này', r.data.customer_activity?.in_period], ['Tổng phiên tư vấn', r.data.customer_activity?.total]
  ].map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{number(value)}</dd></div>)}</dl>
  <p className="pc-muted">Một lượt truy cập là một phiên duyệt website; sau 30 phút không chuyển trang sẽ bắt đầu phiên mới. Phiên tư vấn được tính riêng khi khách bắt đầu trao đổi. Không phải số người duy nhất.</p>
  <p className="pc-muted">Lượt truy cập được theo dõi từ {r.data.website_activity?.tracking_started_at ? date(r.data.website_activity.tracking_started_at) : 'khi bật theo dõi'}, không có dữ liệu truy cập trước thời điểm này. Bao gồm production và sandbox; không tính đại lý đã xóa hoặc tư vấn do chuyên viên tạo.</p>
  {r.data.from_time && <p className="pc-muted">Thống kê tháng này: {date(r.data.from_time)} → {date(r.data.server_time)} · Asia/Ho_Chi_Minh</p>}</Panel>
  <div className="pc-chart-pair"><ActivityChart title="Lượt truy cập website" activity="website_activity" unit="Lượt truy cập" /><ActivityChart title="Khách bắt đầu tư vấn" activity="customer_activity" unit="Phiên tư vấn" /></div>
  <ChartPanel title="Trạng thái đại lý" path="/platform/console/overview" timed={false}>{data => <><ReportChart items={['active', 'provisioning', 'suspended', 'closing'].map((key, index) => ({label: ['Hoạt động', 'Thiết lập', 'Tạm dừng', 'Đang đóng'][index], value: data.tenants[key] ?? 0}))} xLabel="Trạng thái hiện tại" yLabel="Số đại lý" /><p className="pc-muted">Số đại lý là ảnh chụp hiện tại, không thay đổi theo kỳ báo cáo.</p></>}</ChartPanel><Panel title="Cần kiểm tra">{r.data.exceptions.length ? <Rows headers={['Đại lý', 'Công việc', 'Trạng thái', 'Ngoại lệ']}>{r.data.exceptions.map(j => <tr key={j.id}><td><Link href={`/platform/tenants/${j.tenant_id}`}>{j.tenant_name}</Link></td><td>{j.kind}</td><td><Badge value={j.state} /></td><td>{j.error_code || 'Chưa có mã lỗi'}</td></tr>)}</Rows> : <Empty>Không có job thất bại hoặc chưa xác định trong danh sách hiện tại.</Empty>}<Link href="/platform/operations">Kiểm tra vận hành và giao thư →</Link></Panel><Panel title="Thay đổi gần đây"><AuditRows items={r.data.audit} /><Link href="/platform/audit">Mở toàn bộ nhật ký →</Link></Panel><Panel title="Phiên vận hành"><p>{r.data.operator.name} · Mã người vận hành: <code>{r.data.operator.id}</code></p><p className="pc-muted">Chủ đại lý sử dụng mã này để phê duyệt hỗ trợ có thời hạn.</p></Panel></>}</>;
}
function ActivityChart({ title, activity, unit }) {
  return <ChartPanel title={title} path="/platform/console/overview">{(data, period) => <ReportChart items={data[activity]?.trend?.map(row => ({label: bucketLabel(row.bucket, period === 'day'), value: row.visits}))} xLabel={period === 'day' ? 'Giờ (GMT+7)' : 'Ngày (GMT+7)'} yLabel={unit} />}</ChartPanel>;
}
function Directory() {
  const f = useFilters(),
    r = useConsoleResource(`/platform/console/directory?${new URLSearchParams({
      q: f.q,
      page: f.page,
      state: f.state,
      environment: f.environment
    })}`);
  return <><Heading title="Đại lý" description="Tìm khách hàng, xem tình trạng hiện tại và mở công việc cần xử lý."><Link href="/platform/tenants/new" className="pc-primary">Tạo đại lý</Link></Heading><Filter filters={f} directory /><LoadState resource={r} />{r.data && <>{r.data.items.length ? <Rows headers={['Đại lý', 'Trạng thái', 'Môi trường', 'Ngày tạo']}>{r.data.items.map(t => <tr key={t.id}><td><Link href={`/platform/tenants/${t.id}`}>{t.name}</Link><small>{t.slug}</small></td><td><Badge value={t.state} /></td><td>{t.environment}</td><td>{date(t.created_at)}</td></tr>)}</Rows> : <Empty>Không có đại lý phù hợp. Đổi bộ lọc hoặc tạo đại lý mới.</Empty>}<Pager data={r.data} onPage={page => f.set({
        page
      })} /></>}</>;
}
function Provision() {
  const router = useRouter();
  return <><Heading title="Tạo đại lý" description="Tạo không gian mới và gửi lời mời nhận quyền sở hữu. Kỳ trả phí được thiết lập riêng." /><ReviewForm title="Thông tin chủ đại lý" path="/platform/tenants" fields={[{
      name: 'name',
      label: 'Tên đại lý',
      maxLength: 200
    }, {
      name: 'slug',
      label: 'Slug',
      maxLength: 64,
      pattern: '[a-z0-9][a-z0-9-]{0,63}'
    }, {
      name: 'owner_email',
      label: 'Email chủ đại lý',
      type: 'email',
      maxLength: 254
    }, reasonField]} onDone={r => router.push(`/platform/tenants/${r.id}/setup`)} /></>;
}
function Agency({
  tenantId,
  section
}) {
  const r = useConsoleResource(`/platform/tenants/${tenantId}`),
    base = `/platform/tenants/${tenantId}`;
  return <main className="pc-main"><Link href="/platform/tenants" className="pc-back">← Danh sách đại lý</Link><LoadState resource={r} />{r.data && <><header className="pc-agency"><div><h1>{r.data.tenant.name}</h1><p>{r.data.tenant.slug} · {r.data.tenant.environment}</p></div><div className="pc-actions"><Badge value={r.data.tenant.state} /><button onClick={r.reload} disabled={r.loading}>Tải lại dữ liệu</button></div></header><nav className="pc-tabs" aria-label="Quản lý đại lý">{sections.map(([key, title]) => <Link key={key} aria-current={section === key ? 'page' : undefined} href={`${base}${key ? '/' + key : ''}`}>{title}</Link>)}</nav>{section === 'logs' ? <AiTraceExplorer platform tenantId={tenantId} /> : section === 'audit' ? <Audit tenantId={tenantId} /> : section === 'members' ? <Identities tenantId={tenantId} /> : section === 'ai' ? <><AiDashboard tenantId={tenantId} /><PlatformAgencyTasks data={r.data} section="ai" reload={r.reload} /></> : section ? <PlatformAgencyTasks key={`${tenantId}:${section}`} data={r.data} section={section} reload={r.reload} /> : <><Panel title="Tình trạng hiện tại"><p>Subscription: <strong>{r.data.billing.subscription?.state || 'Chưa có kỳ trả phí'}</strong></p><p>{r.data.billing.terms.length ? `Kỳ gần nhất kết thúc: ${date(r.data.billing.terms.at(-1).ends_at)}` : 'Chưa có kỳ dịch vụ.'}</p><div className="pc-actions"><Link className="pc-primary" href={`${base}/${r.data.tenant.state === 'PROVISIONING' ? 'setup' : 'billing'}`}>{r.data.tenant.state === 'PROVISIONING' ? 'Tiếp tục thiết lập' : 'Xem thanh toán'}</Link><Link href={`${base}/ai`}>Kiểm tra AI & ngân sách</Link></div></Panel><Panel title="Chi phí nhà cung cấp từ trước đến nay"><CostTable items={r.data.costs} /></Panel><Panel title="Ngoại lệ gần nhất">{r.data.job_exceptions.length ? <Rows headers={['Công việc', 'Trạng thái', 'Mã lỗi', 'Thời gian']}>{r.data.job_exceptions.map(j => <tr key={j.id}><td>{j.kind}<small>{j.id}</small></td><td><Badge value={j.state} /></td><td>{j.error_code || 'Chưa xác định'}</td><td>{date(j.created_at)}</td></tr>)}</Rows> : <Empty>Không có ngoại lệ trong danh sách hiện tại.</Empty>}</Panel></>}</>}</main>;
}
function AiDashboard({
  tenantId
}) {
  const r = useConsoleResource(`/platform/console/ai?period=month${tenantId ? '&tenant_id=' + tenantId : ''}`);
  return <><Heading title={tenantId ? 'AI của đại lý' : 'AI toàn nền tảng'} description="Chi phí từ receipts, credits từ sổ sử dụng. Traces được thu thập độc lập.">{!tenantId && <Link href="/platform/ai/settings" className="pc-primary">Cấu hình AI</Link>}</Heading><LoadState resource={r} />{r.data && <><p className="pc-muted">{date(r.data.from_time)} → {date(r.data.server_time)} · {r.data.timezone}</p><Panel title="Chính sách hiện hành"><p>AI toàn nền tảng: {r.data.runtime?.assistance_enabled ? 'Được phép chạy' : 'Tạm dừng'} · models: {r.data.platform_policy?.approved_models?.join(', ') || 'Chưa phê duyệt'}.</p>{tenantId && <p>Chính sách đại lý: {r.data.agency_policy ? `${r.data.agency_policy.enabled ? 'Bật' : 'Tắt'} · preset ${r.data.agency_policy.preset_version} · giới hạn ${r.data.agency_policy.input_character_limit} ký tự` : 'Chưa cấu hình'}</p>}</Panel><Panel title="Sử dụng và độ phủ · tháng này"><CostTable items={r.data.costs} /><p>{number(r.data.credits_committed)} credits đã chốt · {number(r.data.jobs.completed)} job hoàn thành · {number(r.data.jobs.failed)} thất bại · {number(r.data.jobs.unknown)} chưa rõ.</p></Panel><ChartPanel title="Lượt gọi nhà cung cấp" path={`/platform/console/ai${tenantId ? '?tenant_id=' + tenantId : ''}`}>{(data, period) => <Trend items={data.trend} period={period} fromTime={data.from_time} toTime={data.server_time} />}</ChartPanel>{!tenantId && <Panel title="Chi phí theo đại lý">{r.data.agencies.length ? <Rows headers={['Đại lý', 'Bên chi trả', 'Lượt gọi / chưa đo', 'Chi phí đo được']}>{r.data.agencies.map((a, i) => <tr key={i}><td><Link href={`/platform/tenants/${a.tenant_id}/ai`}>{a.name}</Link></td><td>{label(a.payer)}</td><td>{a.attempts} / {a.unknown_attempts}</td><td>{cost(a.measured_microunits, a.currency)}</td></tr>)}</Rows> : <Empty />}<p className="pc-muted">Tối đa 50 nhóm đại lý/tiền tệ/bên chi trả có nhiều lượt gọi nhất trong kỳ. Tổng phía trên bao gồm toàn bộ.</p></Panel>}</>}</>;
}
function Trend({ items, period, fromTime, toTime }) {
  if (!items.length) return <Empty>Chưa có lịch sử gọi nhà cung cấp trong kỳ này.</Empty>;
  const hourly = period === 'day', step = hourly ? 3600000 : 86400000, offset = 7 * 3600000;
  const bucketFor = value => Math.floor((Date.parse(value.length === 10 ? value + 'T00:00:00+07:00' : value) + offset) / step) * step - offset;
  const byBucket = new Map();
  for (const row of items) {
    const bucket = bucketFor(row.day);
    byBucket.set(bucket, (byBucket.get(bucket) || 0) + row.attempts);
  }
  // A successful receipt query establishes zero calls for missing time buckets.
  const start = fromTime ? bucketFor(fromTime) : Math.min(...byBucket.keys());
  const end = toTime ? bucketFor(toTime) : Math.max(...byBucket.keys());
  const values = [];
  for (let bucket = start; bucket <= end && values.length < 2161; bucket += step) {
    values.push({ label: bucketLabel(new Date(bucket).toISOString(), hourly), value: byBucket.get(bucket) || 0 });
  }
  return <><ReportChart items={values} xLabel={hourly ? 'Giờ (GMT+7)' : 'Ngày (GMT+7)'} yLabel="Lượt gọi" /><details><summary>Chi tiết chi phí theo thời gian</summary><Rows headers={['Thời gian', 'Bên chi trả / tiền tệ', 'Lượt gọi', 'Chưa đo', 'Chi phí']}>{items.map((row, index) => <tr key={index}><td>{date(row.day)}</td><td>{label(row.payer)} · {row.currency}</td><td>{row.attempts}</td><td>{row.unknown_attempts}</td><td>{cost(row.measured_microunits, row.currency)}</td></tr>)}</Rows></details></>;
}
function CurrentValues({ items }) {
  return <dl className="pc-current-values">{items.map(([name, value]) => <div style={{display: 'contents'}} key={name}><dt>{name}</dt><dd>{value ?? 'Chưa cấu hình'}</dd></div>)}</dl>;
}
function AiSettings() {
  const r = useConsoleResource('/platform/ai'), params = useSearchParams();
  const section = ['runtime', 'policy', 'prices'].includes(params.get('section')) ? params.get('section') : 'runtime';
  return <><Heading title="Cấu hình AI nền tảng" description="Xem cấu hình đang áp dụng trước khi chỉnh sửa. Thay đổi tại đây áp dụng cho mọi đại lý."><button onClick={r.reload} disabled={r.loading}>Tải lại dữ liệu</button></Heading>
    <nav className="pc-settings-nav" aria-label="Nhóm cấu hình AI">{[['runtime', 'Vận hành & giới hạn'], ['policy', 'Models & chính sách'], ['prices', 'Giá nhà cung cấp']].map(([key, title]) => <Link key={key} href={`/platform/ai/settings?section=${key}`} aria-current={section === key ? 'page' : undefined}>{title}</Link>)}</nav>
    <LoadState resource={r} />{r.data && <>
      {section === 'runtime' && <><Panel title="Vận hành hiện tại"><Badge value={r.data.runtime.assistance_enabled ? 'ACTIVE' : 'SUSPENDED'} /><CurrentValues items={[
        ['AI toàn nền tảng', r.data.runtime.assistance_enabled ? 'Cho phép theo chính sách' : 'Tạm dừng'],
        ['Giới hạn hằng ngày', `${number(r.data.runtime.daily_call_limit)} lượt gọi/ngày`],
        ['Phiên bản vận hành', number(r.data.runtime.version)]
      ]} /><p className="pc-muted">Quyền, kỳ dịch vụ và ngân sách của từng đại lý vẫn được kiểm tra.</p></Panel>
      <details className="pc-setting-edit"><summary>Chỉnh sửa trạng thái AI</summary><ReviewForm title="Tạm dừng hoặc mở AI" path="/platform/ai-pause" method="PATCH" fields={[{
        name: 'enabled', label: 'Trạng thái mới', type: 'select', value: String(r.data.runtime.assistance_enabled),
        options: [['false', 'Tạm dừng'], ['true', 'Cho phép theo chính sách']]
      }, reasonField]} build={v => ({ ...v, version: r.data.runtime.version, enabled: v.enabled === 'true' })} onDone={r.reload} /></details>
      <details className="pc-setting-edit"><summary>Chỉnh sửa giới hạn hằng ngày</summary><ReviewForm title="Giới hạn lượt gọi hằng ngày" path="/platform/console/runtime" method="PATCH" fields={[{
        name: 'daily_call_limit', label: 'Lượt gọi tối đa mỗi ngày', type: 'number', min: 1, value: r.data.runtime.daily_call_limit
      }, consoleReasonField]} build={v => ({ ...v, version: r.data.runtime.version, daily_call_limit: Number(v.daily_call_limit) })} onDone={r.reload} /></details></>}
      {section === 'policy' && <><Panel title="Chính sách đang áp dụng"><CurrentValues items={[
        ['Models được phép', r.data.policy?.approved_models?.join('\n') || 'Chưa phê duyệt'],
        ['Presets được phép', r.data.policy?.approved_presets?.join('\n') || 'Chưa phê duyệt'],
        ['Giới hạn đầu vào', r.data.policy ? `${number(r.data.policy.max_input_characters)} ký tự` : 'Chưa cấu hình'],
        ['Hỗ trợ thời gian thực', r.data.policy?.automatic_allowed ? 'Cho phép đại lý bật' : 'Chỉ phân tích theo yêu cầu'],
        ['Phiên bản chính sách', r.data.policy?.version],
        ['Tham chiếu phê duyệt', r.data.policy?.approval_reference],
        ['Thời điểm ghi nhận', r.data.policy?.created_at ? date(r.data.policy.created_at) : null]
      ]} /></Panel><details className="pc-setting-edit"><summary>Chỉnh sửa models & chính sách</summary><PolicySettings policy={r.data.policy} reload={r.reload} /></details></>}
      {section === 'prices' && <PriceApproval />}
    </>}
  </>;
}
function PriceApproval() {
  const r = useConsoleResource('/platform/console/ai?days=1');
  return <><Panel title="Giá đã phê duyệt gần nhất"><LoadState resource={r} />{r.data && (r.data.prices?.length ? <Rows headers={['Model / nhà cung cấp', 'Hiệu lực', 'Tiền tệ', 'Giá vào / ra / cache', 'Tham chiếu']}>{r.data.prices.map(p => <tr key={p.id}><td>{p.model}<small>{p.provider}</small></td><td>{date(p.starts_at)} → {date(p.ends_at)}</td><td>{p.currency}</td><td>{number(p.input_microunits_per_million)} / {number(p.output_microunits_per_million)} / {number(p.cached_microunits_per_million)}</td><td>{p.approval_reference}</td></tr>)}</Rows> : <Empty>Chưa có giá đã phê duyệt.</Empty>)}</Panel><details className="pc-setting-edit"><summary>Phê duyệt giá mới</summary><ReviewForm title="Phê duyệt giá nhà cung cấp" description="Tạo phiên bản giá bất biến; giữ nguyên giá gắn với receipts trước đây. Đơn vị: microunit tiền tệ trên một triệu tokens." path="/platform/console/prices" fields={[{
    name: 'provider',
    label: 'Nhà cung cấp'
  }, {
    name: 'model',
    label: 'Model'
  }, {
    name: 'currency',
    label: 'Tiền tệ',
    pattern: '[A-Z]{3}',
    value: 'USD'
  }, {
    name: 'starts_at',
    label: 'Hiệu lực từ',
    type: 'datetime-local'
  }, {
    name: 'ends_at',
    label: 'Hiệu lực đến',
    type: 'datetime-local'
  }, ...['input', 'output', 'cached'].map((name, i) => ({
    name: `${name}_microunits_per_million`,
    label: ['Giá tokens vào', 'Giá tokens ra', 'Giá tokens cache'][i],
    type: 'number',
    min: 0,
  })), {
    name: 'approval_reference',
    label: 'Tham chiếu giá được duyệt'
  }, consoleReasonField]} build={v => {
    const body = {
      ...v,
      starts_at: new Date(v.starts_at).toISOString(),
      ends_at: new Date(v.ends_at).toISOString()
    };
    for (const n of ['input', 'output', 'cached']) body[`${n}_microunits_per_million`] = Number(v[`${n}_microunits_per_million`]);
    return body;
  }} onDone={r.reload} /></details></>;
}
function Identities({
  tenantId
}) {
  const f = useFilters(),
    r = useConsoleResource(`/platform/console/identities?${new URLSearchParams({
      q: f.q,
      page: f.page,
      ...(tenantId ? {
        tenant_id: tenantId
      } : {})
    })}`),
    [selected, setSelected] = useState(null);
  useEffect(() => {
    if (r.data) setSelected(current => current ? r.data.items.find(u => u.id === current.id) || null : null);
  }, [r.data]);
  return <><Heading title={tenantId ? 'Thành viên đại lý' : 'Tài khoản & quyền'} description="Phân biệt trạng thái tài khoản toàn hệ thống và quyền trong từng đại lý."><button onClick={r.reload} disabled={r.loading}>Tải lại dữ liệu</button></Heading><Filter filters={f} /><LoadState resource={r} />{r.data && <>{r.data.items.length ? <Rows headers={['Tài khoản', 'Trạng thái', 'Đại lý / vai trò', 'Thao tác']}>{r.data.items.map(u => <tr key={u.id}><td>{u.username || 'Không có tên đăng nhập'}<small>{u.verified_email || 'Chưa xác minh email'}</small></td><td><Badge value={u.state} /></td><td>{u.memberships.map(m => <p key={m.id}>{m.tenant_name} · {label(m.role)} · {label(m.state)}</p>)}</td><td><button onClick={() => setSelected(u)}>Quản lý {u.username || u.verified_email}</button></td></tr>)}</Rows> : <Empty />}<Pager data={r.data} onPage={page => {
        setSelected(null);
        f.set({
          page
        });
      }} /></>}{selected && <Panel key={selected.id} title={`Quản lý: ${selected.username || selected.verified_email}`}><button onClick={() => setSelected(null)}>Đóng quản lý</button>{<ReviewForm title="Trạng thái tài khoản toàn hệ thống" description="Thao tác ảnh hưởng tất cả đại lý của tài khoản này và thu hồi phiên hiện hành." path={`/platform/console/identities/${selected.id}`} fields={[{
        name: 'state',
        label: 'Trạng thái',
        type: 'select',
        value: selected.state,
        options: ['ACTIVE', 'DISABLED']
      }, consoleReasonField]} build={v => ({
        ...v,
        version: selected.session_version
      })} onDone={() => {
        setSelected(null);
        r.reload();
      }} />}{selected.memberships.map(m => <ReviewForm key={m.id} title={`Quyền tại ${m.tenant_name}`} path={`/platform/console/members/${m.id}`} fields={[{
        name: 'role',
        label: 'Vai trò',
        type: 'select',
        value: m.role,
        options: ['OWNER', 'ADMIN', 'SALE']
      }, {
        name: 'state',
        label: 'Trạng thái thành viên',
        type: 'select',
        value: m.state,
        options: ['ACTIVE', 'REVOKED']
      }, {
        name: 'sales_capability',
        label: 'Quyền tư vấn',
        type: 'select',
        value: String(m.sales_capability),
        options: [['true', 'Có'], ['false', 'Không']]
      }, consoleReasonField]} build={v => ({
        ...v,
        version: m.version,
        sales_capability: v.sales_capability === 'true'
      })} onDone={() => {
        setSelected(null);
        r.reload();
      }} />)}<p><Link href="/staff/recovery">Mở quy trình khôi phục mật khẩu</Link> · Mật khẩu được gửi qua quy trình xác minh, không hiển thị trong console.</p></Panel>}</>;
}
function Audit({
  tenantId
}) {
  const f = useFilters(),
    r = useConsoleResource(`/platform/console/audit?${new URLSearchParams({
      q: f.q,
      page: f.page,
      days: f.days,
      ...(tenantId ? {
        tenant_id: tenantId
      } : {})
    })}`);
  return <><Heading title="Nhật ký vận hành" description="Tìm theo thao tác, lý do hoặc người vận hành. Thời gian hiển thị theo Việt Nam." /><Filter filters={f} period /><LoadState resource={r} />{r.data && <><AuditRows items={r.data.items} /><Pager data={r.data} onPage={page => f.set({
        page
      })} /></>}</>;
}
function AuditRows({
  items
}) {
  return items.length ? <Rows headers={['Thời gian', 'Đại lý', 'Người vận hành', 'Thao tác / lý do']}>{items.map(a => <tr key={a.id}><td>{date(a.created_at)}</td><td>{a.tenant_id ? <Link href={`/platform/tenants/${a.tenant_id}`}>{a.tenant_name || 'Mở đại lý'}</Link> : 'Toàn nền tảng'}</td><td>{a.actor_name || a.actor_id}</td><td>{a.action}<small>{a.reason}</small></td></tr>)}</Rows> : <Empty>Chưa có thay đổi trong phạm vi này.</Empty>;
}
function Settings() {
  return <><Heading title="Cài đặt nền tảng" description="Chọn đúng phạm vi cấu hình. Giá trị bí mật không được hiển thị trên trình duyệt." /><Rows headers={['Cấu hình', 'Phạm vi', 'Nơi quản lý']}>{[['Chính sách, models, trạng thái và giới hạn AI', 'Toàn nền tảng', '/platform/ai/settings', 'Mở cấu hình AI'], ['Ngân sách và thời hạn logs', 'Một đại lý', '/platform/tenants', 'Chọn đại lý'], ['Tài khoản và quyền thành viên', 'Tài khoản / đại lý', '/platform/identities', 'Mở tài khoản'], ['Đối soát và giao thư', 'Vận hành', '/platform/operations', 'Mở vận hành']].map(([name, scope, path, action]) => <tr key={name}><td>{name}</td><td>{scope}</td><td><Link href={path}>{action}</Link></td></tr>)}<tr><td>Database, provider credentials, email và hosting</td><td>Cấu hình triển khai</td><td>Quản lý trong môi trường triển khai; không chỉnh sửa qua console.</td></tr></Rows></>;
}
