import { UnitImage } from './MediaImage';
import { formatBillion, labels } from '../lib/api';
import MatchAssessment from './MatchAssessment';

export default function Recommendation({ item, current = true }) {
  const e = item.evidence || {};
  const u = e.unit || item;
  const f = item.finance;
  const show = value => value == null ? 'Chưa xác minh' : Array.isArray(value) ? value.join(', ') : typeof value === 'object' ? Object.keys(value).filter(k => value[k]).map(k => labels[k] || k).join(', ') : String(value);
  return <article className="unit recommendation-unit sales-recommendation">
    <div className="sales-recommendation-heading"><div>
      <h3>{item.title || u.project_name || `Bất động sản ${item.unit_id}`}</h3>
      <strong className="sales-property-price">{formatBillion(u.price)}</strong>
      <p>{u.bedrooms ?? 'Chưa rõ'} phòng ngủ · {u.area == null ? 'Chưa rõ diện tích' : `${Number(u.area).toFixed(1)} m²`} · {u.district || 'Chưa rõ khu vực'}</p>
    </div><UnitImage unitId={item.unit_id} media={item.media} alt={item.title || u.project_name || item.unit_id} /></div>
    {!current && <p className="match-caution">Đề xuất này chỉ còn trong lịch sử. Kiểm tra bản cập nhật trước khi tư vấn.</p>}
    <MatchAssessment assessment={item.match_assessment} />
    {!item.match_assessment && ['hard', 'matched', 'tradeoffs', 'unknown'].some(key => e[key]?.length) && <details className="sales-evidence"><summary>Xem đối chiếu tiêu chí đã lưu</summary>
      {['hard','matched','tradeoffs','unknown'].map(key => e[key]?.length > 0 && <div key={key}><h4>{({hard:'Điều kiện bắt buộc',matched:'Điểm phù hợp',tradeoffs:'Điểm cần cân nhắc',unknown:'Chưa xác minh'})[key]}</h4><ul>{e[key].map((x,i) => <li key={i}>{labels[x.criterion] || x.criterion}: {show(x.actual ?? x.value)}</li>)}</ul></div>)}
    </details>}
    {f && <aside className="unit-finance-banner"><h4>Ước tính minh họa</h4><p>{f.status === 'MISSING_INPUT' ? 'Chưa đủ tiền tự có, lãi suất hoặc kỳ hạn để tính.' : `Vay ${formatBillion(f.principal)} · ${f.months} tháng · Khoảng ${formatBillion(f.monthly)}/tháng`}</p><p>{f.notice}</p></aside>}
  </article>;
}
