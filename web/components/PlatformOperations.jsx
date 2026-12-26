"use client";

import Link from 'next/link';
import { Badge, date, Empty, evidenceField, Heading, LoadState, Panel, reasonField, ReviewForm, Rows, useConsoleResource } from './PlatformUI';
export default function PlatformOperations() {
  const r = useConsoleResource('/platform/maintenance'),
    health = useConsoleResource('/platform/console/overview');
  return <main className="pc-main"><Heading title="Vận hành nền tảng" description="Kiểm tra bằng chứng dịch vụ, công việc cần đối soát và giao thư." /><LoadState resource={health} />{health.data && <Panel title="Sức khỏe được quan sát"><Rows headers={['Nguồn', 'Quan sát', 'Thời điểm']}>{[['API', 'Phản hồi được xác thực'], ['Database', 'Truy vấn hoàn thành'], ['Worker', 'Chưa có tín hiệu heartbeat được tích hợp'], ['Railway CPU / memory', 'Chưa kết nối telemetry hosting']].map(([name, status]) => <tr key={name}><td>{name}</td><td>{status}</td><td>{['API', 'Database'].includes(name) ? date(health.data.server_time) : 'Chưa có bằng chứng'}</td></tr>)}</Rows><p className="pc-muted">Job lịch sử và độ dài hàng chờ không chứng minh worker đang hoạt động.</p></Panel>}<LoadState resource={r} />{r.data && <><Panel title="Công việc cần kiểm tra">{r.data.work_items.length ? r.data.work_items.map(item => <article className="pc-record" key={item.id}><h3>{item.kind}</h3><p>{date(item.created_at)} · {item.tenant_id && <Link href={`/platform/tenants/${item.tenant_id}`}>Mở đại lý</Link>}</p><ReviewForm title="Ghi nhận kết quả kiểm tra" description="Hoàn tất review không thay đổi sổ thanh toán hoặc tự động xóa dữ liệu." path="/platform/maintenance/complete" fields={[evidenceField, reasonField]} build={v => ({
            ...v,
            id: item.id
          })} onDone={r.reload} /></article>) : <Empty>Không có công việc chưa kiểm tra trong danh sách hiện tại.</Empty>}</Panel><Panel title="Giao thư"><p>{r.data.delivery_counts.map(x => `${x.delivery_state}: ${x.count}`).join(' · ') || 'Chưa có thư.'}</p>{r.data.mail_exceptions.length ? r.data.mail_exceptions.map(m => <article className="pc-record" key={m.id}><h3>{m.purpose} · <Badge value={m.delivery_state} /></h3><p>Message-ID: <code>hm-{m.id}</code> · {m.attempts} lần · {m.error_code}</p>{m.tenant_id && <Link href={`/platform/tenants/${m.tenant_id}/setup`}>Mở thiết lập đại lý</Link>}{m.delivery_state === 'UNKNOWN' && <ReviewForm title="Đối soát giao thư" path="/platform/maintenance/mail-review" fields={[{
            name: 'outcome',
            label: 'Kết quả đã xác minh',
            type: 'select',
            options: [['SENT', 'Nhà cung cấp xác nhận đã nhận thư'], ['NOT_DELIVERED', 'Xác nhận chưa gửi; xếp lại trong giới hạn retry']]
          }, evidenceField, reasonField]} build={v => ({
            ...v,
            id: m.id
          })} onDone={r.reload} />}</article>) : <Empty>Không có ngoại lệ giao thư.</Empty>}</Panel></>}</main>;
}
