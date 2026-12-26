import { formatBillion, labels } from '../lib/api';

function valueText(field, value) {
  if (value == null) return 'Chưa có dữ liệu';
  if (field === 'price') return formatBillion(value);
  if (field === 'amenities') return null;
  if (field === 'area') return `${Number(value).toLocaleString('vi-VN')} m²`;
  if (field === 'property_type') return value === 'HOUSE' ? 'Nhà riêng' : 'Căn hộ';
  return labels[value] || String(value);
}

// v2 (criteria-coverage-v2): co trong so + diem tung phan, moi tieu chi kem `note`; van doc duoc ban v1 da luu
const WEIGHTED = (a) => a.scoring_version === 'criteria-coverage-v2';

export default function MatchAssessment({ assessment }) {
  if (!assessment) return <p className="match-unscored">Chưa có đánh giá mức phù hợp</p>;
  const weighted = WEIGHTED(assessment);
  const groups = weighted
    ? [['Điểm phù hợp', 'matched'], ['Gần đạt', 'partial'], ['Chưa đạt', 'unmet'], ['Chưa xác minh', 'unknown']]
    : [['Điểm phù hợp', 'matched'], ['Điểm cần cân nhắc', 'unmet'], ['Chưa xác minh', 'unknown']];
  const criteriaCount = assessment.criteria_count ?? assessment.applicable_points;
  return <section className="match-assessment" aria-label="Mức phù hợp với nhu cầu">
    <div className="match-heading">
      <strong>{assessment.percentage == null ? 'Đề xuất thăm dò' : `Phù hợp ${assessment.percentage}%`}</strong>
      <span>{assessment.earned_points}/{assessment.applicable_points} điểm{weighted ? ' (có trọng số)' : ' tiêu chí'}</span>
    </div>
    <p className="match-caption">{assessment.percentage == null ? 'Cần làm rõ ngân sách và số phòng ngủ để chấm mức phù hợp.' : (weighted
      ? 'Trọng số: ngân sách 30 · phòng ngủ 20 · khu vực 20 · loại nhà/diện tích/tiện ích 10 · tầng/hướng 5. Lệch ít (vượt giá nhẹ, thiếu 1 phòng, quận giáp ranh…) vẫn được điểm một phần.'
      : 'Tỷ lệ đáp ứng các tiêu chí đã biết, mỗi nhóm tiêu chí có trọng số bằng nhau.')}</p>
    {assessment.cap_note && <p className="match-caution">{assessment.cap_note}</p>}
    {assessment.mandatory_eligible === false &&<p className="match-caution">Gợi ý gần nhu cầu nhất, chưa đáp ứng đầy đủ tiêu chí. Xem các điểm khác biệt bên dưới.</p>}
    {assessment.relaxed && <p className="match-caution">Phương án nới lỏng · đánh giá theo nhu cầu gốc.</p>}
    {groups.map(([title, state]) => {
      const rows = (assessment.reasons || []).filter(r => r.state === state || (!weighted && state === 'unmet' && r.state === 'partial'));
      if (!rows.length) return null;
      return <div className={`match-group match-${state}`} key={state}><h5>{title}</h5><ul>
        {rows.map((r, i) => <li key={`${r.field}-${i}`}><strong>{r.label}</strong>{r.hard ? ' (yêu cầu gốc)' : ''}{r.note ? ` · ${r.note}` : valueText(r.field, r.actual) && r.field !== 'unverified' ? ` · ${valueText(r.field, r.actual)}` : ''}
          {r.details?.length > 0 && <span className="match-details">{r.details.map(d => `${labels[d.name] || d.name}: ${d.state === 'matched' ? 'có' : d.state === 'unknown' ? 'chưa rõ' : 'thiếu'}`).join(' · ')}</span>}
        </li>)}
      </ul></div>;
    })}
    {assessment.assessed_criteria < criteriaCount && <p className="match-caption">Có dữ liệu cho {assessment.assessed_criteria}/{criteriaCount} nhóm tiêu chí. Thông tin chưa rõ không được cộng điểm.</p>}
  </section>;
}
