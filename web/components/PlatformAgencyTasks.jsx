"use client";

import { useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '../lib/api';
import { Badge, date, Empty, evidenceField, LoadState, number, Panel, reasonField, ReviewForm, Rows, useConsoleResource, vnd } from './PlatformUI';
const consoleReasonField = {...reasonField, required: false};
const input = (name, label, extras = {}) => ({
  name,
  label,
  ...extras
});
export default function PlatformAgencyTasks({
  data,
  section,
  reload
}) {
  const tid = data.tenant.id;
  if (section === 'setup') return <Setup data={data} reload={reload} />;
  if (section === 'billing') return <Billing data={data} reload={reload} />;
  if (section === 'ai') return <Budgets data={data} reload={reload} />;
  if (section === 'support') return <Support data={data} reload={reload} />;
  if (section === 'lifecycle') return <><Panel title="Trạng thái đại lý"><p>Hiện tại: <Badge value={data.tenant.state} /></p>{['ACTIVE', 'SUSPENDED'].includes(data.tenant.state) ? <ReviewForm title={data.tenant.state === 'SUSPENDED' ? 'Khôi phục hoạt động' : 'Tạm dừng đại lý'} description="Thay đổi quyền truy cập dịch vụ của đại lý này; không chỉnh sửa kỳ đã mua." path={`/platform/tenants/${tid}/suspension`} fields={[reasonField]} build={v => ({
        ...v,
        version: data.tenant.control_version,
        state: data.tenant.state === 'SUSPENDED' ? 'ACTIVE' : 'SUSPENDED'
      })} onDone={reload} /> : <p>Trạng thái này được điều khiển bởi quy trình thiết lập hoặc đóng dịch vụ.</p>}</Panel><Retention tenantId={tid} /></>;
  return <Empty>Không có công việc tại trang này.</Empty>;
}
function Setup({
  data,
  reload
}) {
  const tid = data.tenant.id,
    r = useConsoleResource(`/platform/console/setup?tenant_id=${tid}`),
    invoice = data.billing.invoices.find(i => i.fulfillment === 'AWAITING_ACTIVATION');
  const readiness = [['terms_and_data_rights', 'Điều khoản và quyền sử dụng dữ liệu'], ['inventory_mapping', 'Kiểm tra dữ liệu tồn kho'], ['safe_policy', 'Chính sách AI an toàn'], ['human_review', 'Thực hành duyệt của con người']];
  return <><Panel title="Tiến độ thiết lập"><LoadState resource={r} />{r.data && <><p>Subscription: {data.billing.subscription?.state || 'Chưa thanh toán'}. Chủ đại lý kích hoạt sau thanh toán và xác minh sẵn sàng.</p><Rows headers={['Email nhận quyền sở hữu', 'Thời hạn', 'Kết quả']}>{r.data.claims.map(c => <tr key={c.id}><td>{c.expected_verified_email}</td><td>{date(c.expires_at)}</td><td>{c.claimed_at ? 'Đã nhận quyền' : new Date(c.expires_at) > new Date(r.data.server_time) ? 'Chờ xác minh' : 'Đã hết hạn'}</td></tr>)}</Rows>{r.data.readiness ? <><p>Người phụ trách: {r.data.readiness.integration_owner} · ghi nhận {date(r.data.readiness.verified_at)} · {r.data.readiness.channel === 'BROWSER' ? 'Sử dụng trên website' : 'Hồ sơ API trước đây'}</p><ul>{readiness.map(([key, title]) => <li key={key}>{title}: {r.data.readiness[key] ? 'Đã xác minh' : 'Chưa xác minh'}</li>)}</ul></> : <Empty>Chưa có hồ sơ xác minh sẵn sàng.</Empty>}</>}</Panel>
 {r.data && <ReviewForm title="Gửi lại lời mời chủ đại lý" description="Lời mời chưa nhận trước đó sẽ hết hiệu lực. Email mới được xếp hàng giao nhận, chưa phải xác nhận đã giao." path={`/platform/console/tenants/${tid}/owner-claim`} fields={[input('owner_email', 'Email chủ đại lý', {
      type: 'email',
      value: r.data.claims[0]?.expected_verified_email
    }), consoleReasonField]} onDone={() => {
      r.reload();
      reload();
    }} />}
 {<ReviewForm title="Xác minh sẵn sàng sử dụng website" description="Áp dụng cho đại lý làm việc trên website. Không yêu cầu tích hợp API hoặc sandbox API." path="/platform/console/readiness" fields={[input('integration_owner', 'Người phụ trách thiết lập', {
      maxLength: 150
    }), evidenceField, ...readiness.map(([name, label]) => input(name, label, {
      type: 'checkbox',
      required: false
    })), consoleReasonField]} build={v => ({
      ...v,
      tenant_id: tid,
      ...Object.fromEntries(readiness.map(([key]) => [key, v[key] === 'on']))
    })} onDone={() => {
      r.reload();
      reload();
    }} />}
 {invoice && data.billing.subscription?.state === 'PAID_AWAITING_ACTIVATION' && <ReviewForm title="Gia hạn thời gian kích hoạt" description={`Hóa đơn ${invoice.id}. Kỳ trả phí chưa được kích hoạt. Mỗi lần gia hạn từ 1 đến 7 ngày theo quy trình hiện hành.`} path="/platform/billing/activation-extension" fields={[input('days', 'Số ngày gia hạn', {
      type: 'number',
      min: 1,
      max: 7,
      value: 1
    }), reasonField]} build={v => ({
      ...v,
      tenant_id: tid,
      invoice_id: invoice.id,
      days: Number(v.days)
    })} onDone={reload} />}
 <p><Link href={`/platform/tenants/${tid}/billing`}>Mở hóa đơn và thanh toán →</Link></p></>;
}
function Billing({
  data,
  reload
}) {
  const [selected, setSelected] = useState(''),
    [task, setTask] = useState('settle');
  const tid = data.tenant.id,
    invoice = data.billing.invoices.find(i => i.id === selected),
    requestKey = useRef(null);
  const choose = (i, action) => {
    requestKey.current = crypto.randomUUID();
    setSelected(i.id);
    setTask(action);
  };
  return <><Panel title="Hóa đơn & kỳ dịch vụ">{data.billing.invoices.length ? <Rows headers={['Hóa đơn', 'Số tiền', 'Trạng thái', 'Công việc']}>{data.billing.invoices.map(i => <tr key={i.id}><td>{i.purpose}<small>{i.id}</small></td><td>{vnd(i.amount_vnd)}</td><td><Badge value={i.status} /><small>{i.fulfillment}</small></td><td>{i.channel === 'MANUAL_BANK' && ['OPEN', 'REVIEW'].includes(i.status) && <button onClick={() => choose(i, 'settle')}>Đối soát</button>}{['PAID', 'REVIEW'].includes(i.status) && <button onClick={() => choose(i, 'adjust')}>Điều chỉnh</button>}</td></tr>)}</Rows> : <Empty>Chưa có hóa đơn. Chủ đại lý tạo đơn mua dịch vụ từ workspace.</Empty>}{data.billing.terms.map(t => <p key={t.id}>Kỳ dịch vụ: {date(t.starts_at)} → {date(t.ends_at)}</p>)}</Panel>
 {invoice && <section className="pc-selected"><h2>{task === 'settle' ? 'Đối soát hóa đơn' : 'Điều chỉnh hóa đơn'}</h2><p><strong>{vnd(invoice.amount_vnd)}</strong> · {invoice.purpose} · <code>{invoice.id}</code></p><button onClick={() => setSelected('')}>Đóng công việc</button>{task === 'settle' ? <ReviewForm key={`${invoice.id}:settle`} title="Ghi nhận giao dịch ngân hàng" description="Chỉ ghi khi kiểm tra giao dịch độc lập tại ngân hàng. Thiếu, thừa, trùng hoặc thanh toán muộn được chuyển sang kiểm tra." path="/platform/billing/manual-settlements" fields={[input('receiving_account_reference', 'Tham chiếu tài khoản nhận đã xác minh', {
        maxLength: 128
      }), input('transaction_reference', 'Mã giao dịch ngân hàng', {
        maxLength: 128
      }), input('amount_vnd', 'Số tiền đã xác minh (VND)', {
        type: 'number',
        min: 1,
        max: 100000000000,
        value: invoice.amount_vnd
      }), evidenceField, reasonField]} build={v => ({
        ...v,
        tenant_id: tid,
        invoice_id: invoice.id,
        currency: 'VND',
        amount_vnd: Number(v.amount_vnd)
      })} onDone={() => {
        setSelected('');
        reload();
      }} /> : <ReviewForm key={`${invoice.id}:adjust`} title="Ghi điều chỉnh có bằng chứng" description="Hoàn tiền/credit note ghi nhận xử lý bên ngoài. Cấp bù tối đa 1.000 actions; đảo chỉ áp dụng grant cấp bù chưa dùng." path="/platform/billing/adjustments" fields={[input('kind', 'Loại điều chỉnh', {
        type: 'select',
        options: [['REFUND', 'Hoàn tiền đã thực hiện'], ['CREDIT_NOTE', 'Credit note'], ['MANUAL_GRANT', 'Cấp bù actions'], ['REVERSAL', 'Đảo cấp bù chưa dùng']]
      }), input('amount_vnd', 'Số tiền ghi nhận (VND)', {
        type: 'number',
        min: 0,
        max: 100000000000,
        value: 0
      }), input('action_delta', 'Actions: dương khi cấp bù, âm khi đảo, 0 khi ghi tiền', {
        type: 'number',
        min: -1000,
        max: 1000,
        value: 0
      }), input('grant_id', 'Grant cấp bù cần đảo', {
        type: 'select',
        required: false,
        options: [['', 'Không áp dụng'], ...data.credit_grants.filter(g => g.kind === 'ADJUSTMENT' && !g.reversed).map(g => [g.id, `${g.actions} actions · ${g.id}`])]
      }), input('external_reference', 'Tham chiếu xử lý bên ngoài'), reasonField]} build={v => ({
        ...v,
        tenant_id: tid,
        invoice_id: invoice.id,
        amount_vnd: Number(v.amount_vnd),
        action_delta: Number(v.action_delta),
        grant_id: v.grant_id || null,
        request_key: requestKey.current
      })} onDone={() => {
        setSelected('');
        reload();
      }} />}</section>}
 <Panel title="Grants và điều chỉnh">{data.credit_grants.length ? <Rows headers={['Grant', 'Actions cấp ban đầu', 'Thời hạn', 'Trạng thái']}>{data.credit_grants.map(g => <tr key={g.id}><td>{g.kind}<small>{g.id}</small></td><td>{number(g.actions)}</td><td>{date(g.expires_at)}</td><td>{g.reversed ? 'Đã đảo' : 'Giữ lịch sử; số dư tùy sử dụng'}</td></tr>)}</Rows> : <Empty>Chưa có grant.</Empty>}{data.adjustments.map(a => <p key={a.id}>{a.kind} · {vnd(a.amount_vnd)} · {a.action_delta} actions · {a.reason}</p>)}</Panel></>;
}
function micro(value) {
  if (!/^\d+(\.\d{1,6})?$/.test(value)) throw new Error('Số tiền cần không âm và có tối đa 6 chữ số thập phân.');
  const [whole, fraction = ''] = value.split('.');
  const n = Number(whole) * 1000000 + Number(fraction.padEnd(6, '0'));
  if (!Number.isSafeInteger(n)) throw new Error('Số tiền vượt giới hạn.');
  return n;
}
function Budgets({
  data,
  reload
}) {
  return <><Panel title="Ngân sách nhà cung cấp">{data.budgets.length ? <Rows headers={['Bên chi trả', 'Giới hạn lượt gọi', 'Tiền tệ', 'Hết hạn']}>{data.budgets.map(b => <tr key={b.id}><td>{b.payer}</td><td>{b.used_provider_attempts} / {b.max_provider_attempts}</td><td>{b.currency}</td><td>{date(b.ends_at)}</td></tr>)}</Rows> : <Empty>Chưa có ngân sách được duyệt.</Empty>}</Panel>{<ReviewForm title="Duyệt ngân sách hữu hạn" description="Khoản duyệt mới giữ nguyên lịch sử ngân sách trước đây. Giới hạn không thay thế quyền và chính sách AI." path={`/platform/tenants/${data.tenant.id}/provider-budgets`} fields={[input('payer', 'Bên chi trả', {
      type: 'select',
      options: ['TENANT', 'PLATFORM']
    }), input('currency', 'Tiền tệ', {
      pattern: '[A-Z]{3}',
      value: 'USD'
    }), input('hours', 'Thời hạn (giờ)', {
      type: 'number',
      min: 1,
      max: 744
    }), input('max_provider_attempts', 'Lượt gọi tối đa', {
      type: 'number',
      min: 1,
      max: 10000
    }), input('per_attempt_amount', 'Dự phòng mỗi lượt (đơn vị tiền tệ)', {
      type: 'number',
      min: 0.000001,
      max: 1000,
      step: '0.000001'
    }), input('total_amount', 'Tổng dự phòng (đơn vị tiền tệ)', {
      type: 'number',
      min: 0.000001,
      max: 100000,
      step: '0.000001'
    }), input('approval_reference', 'Tham chiếu phê duyệt'), reasonField]} build={v => {
      const {
        per_attempt_amount,
        total_amount,
        ...body
      } = v;
      return {
        ...body,
        hours: Number(v.hours),
        max_provider_attempts: Number(v.max_provider_attempts),
        per_attempt_ceiling_microunits: micro(per_attempt_amount),
        cost_ceiling_microunits: micro(total_amount)
      };
    }} onDone={reload} />}<Link href={`/platform/tenants/${data.tenant.id}/logs`}>Kiểm tra traces và cấu hình logs →</Link></>;
}
function Support({
  data,
  reload
}) {
  const [exports, setExports] = useState({}),
    [error, setError] = useState(''),
    [busy, setBusy] = useState('');
  const lock = useRef(false);
  async function create(g) {
    if (lock.current) return;
    lock.current = true;
    setBusy(g.id);
    setError('');
    try {
      const result = await api(`/platform/support/${g.id}/exports`, 'POST');
      setExports(v => ({
        ...v,
        [g.id]: result
      }));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
      lock.current = false;
    }
  }
  return <><Panel title="Hỗ trợ có phê duyệt"><p>Chủ đại lý phải xác thực lại và phê duyệt người vận hành cụ thể. Quyền hỗ trợ tối đa 15 phút, có phạm vi riêng.</p><p>Hướng dẫn chủ đại lý mở <Link href="/workspace/support">Phê duyệt hỗ trợ</Link>. Mã người vận hành có tại tổng quan nền tảng.</p>{error && <p role="alert">{error}</p>}{data.support_grants.length ? data.support_grants.map(g => {
        const active = !g.revoked_at && new Date(g.expires_at) > new Date();
        return <article className="pc-record" key={g.id}><h3>{g.scope}</h3><p>{g.reason} · Hết hạn {date(g.expires_at)} · {active ? 'Kiểm tra quyền hiện hành trước khi dùng' : 'Đã hết hiệu lực'}</p>{active && g.scope === 'SUPPORT_EXPORT' && <button disabled={!!busy} onClick={() => create(g)}>{busy === g.id ? 'Đang tạo…' : 'Tạo bản xuất được phê duyệt'}</button>}{exports[g.id] && <p><a href={`/api/hm/platform/support/${g.id}/exports/${exports[g.id].export_id}`} download>Tải bản xuất · hết hạn {date(exports[g.id].expires_at)}</a></p>}{!g.revoked_at && <ReviewForm title="Thu hồi quyền hỗ trợ" path={`/platform/tenants/${data.tenant.id}/support/${g.id}/revoke`} fields={[reasonField]} onDone={reload} />}</article>;
      }) : <Empty>Chưa có phê duyệt hỗ trợ. Không thể xuất dữ liệu riêng.</Empty>}</Panel></>;
}
function Retention({
  tenantId
}) {
  const [data, setData] = useState(null),
    [error, setError] = useState('');
  const send = async () => {
    try {
      setError('');
      setData(await api('/platform/retention/view', 'POST', {
        tenant_id: tenantId,
        reason: 'Operator inspected retention status'
      }));
    } catch (e) {
      setError(e.message);
    }
  };
  const common = [reasonField],
    build = v => ({
      ...v,
      tenant_id: tenantId
    });
  return <Panel title="Lưu giữ và đóng dịch vụ"><p>Kiểm tra điều kiện, holds và bằng chứng trước khi thực hiện. Đại lý nội bộ không thuộc quy trình xóa này.</p><button onClick={send}>Kiểm tra trạng thái lưu giữ</button>{error && <p role="alert">{error}</p>}{data && <><p>Giai đoạn: {data.window.phase} · mốc xóa: {date(data.window.delete_after)}</p><ReviewForm title="Đặt hold lưu giữ" path="/platform/retention/hold" fields={[input('expires_at', 'Hold đến', {
        type: 'datetime-local'
      }), evidenceField, ...common]} build={v => ({
        ...build(v),
        expires_at: new Date(v.expires_at).toISOString()
      })} onDone={send} />{data.holds.filter(h => !h.released_at).map(h => <ReviewForm key={h.id} title={`Giải phóng hold: ${h.reason}`} path="/platform/retention/release_hold" fields={common} build={v => ({
        ...build(v),
        id: h.id
      })} onDone={send} />)}{data.window.phase === 'DELETE_ELIGIBLE' ? <><ReviewForm title="Phê duyệt phiên bản chính sách lưu giữ" path="/platform/retention/policy" fields={[input('version', 'Phiên bản chính sách'), input('approval_reference', 'Tham chiếu phê duyệt'), ...common]} /><ReviewForm title="Chuẩn bị hồ sơ xóa" path="/platform/retention/prepare" fields={[input('policy_version', 'Phiên bản chính sách đã phê duyệt'), ...common]} build={build} onDone={send} />{data.tombstone && <><ReviewForm title="Ghi bằng chứng registry bên ngoài" path="/platform/retention/registry" fields={[evidenceField, ...common]} build={build} onDone={send} />{data.asset_tasks.filter(a => !a.completed_at).map(a => <ReviewForm key={a.id} title={`Xác minh đã dọn tài sản: ${a.public_id}`} path="/platform/retention/asset_complete" fields={[evidenceField, ...common]} build={v => ({
            ...build(v),
            id: a.id
          })} onDone={send} />)}<ReviewForm title="Xóa dữ liệu riêng đủ điều kiện" description="Không thể hoàn tác. Máy chủ kiểm tra lại paid window, holds, runtime drain và bằng chứng tài sản; giữ chứng từ tài chính." path="/platform/retention/purge" fields={[input('runtime_drain_reference', 'Bằng chứng runtime đã ngừng sử dụng dữ liệu'), ...common]} build={build} onDone={send} submitLabel="Xác nhận xóa dữ liệu đủ điều kiện" /></>}</> : <p>Chưa đủ điều kiện xóa. Các kỳ còn hiệu lực hoặc cửa sổ lưu giữ được bảo vệ.</p>}</>}</Panel>;
}
