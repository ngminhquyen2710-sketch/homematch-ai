import Link from 'next/link';
import './subscription-plans.css';
const number = value => new Intl.NumberFormat('vi-VN').format(value);
const price = value => `${number(value)} ₫`;
export default function SubscriptionPlans({ plans, selectedId, onSelect, disabled=false }) {
  return <div className="subscription-plans">{plans.map(plan=>{
    const content = <><div className="subscription-plan-heading"><h3>{plan.name}</h3>{plan.featured && <span>Đề xuất</span>}</div><p className="subscription-plan-description">{plan.description}</p><p className="subscription-plan-price">{price(plan.first_price_vnd)}<small>/ {plan.term_days} ngày</small></p><p className="subscription-plan-renewal">Gia hạn {price(plan.renewal_price_vnd)} / kỳ</p><ul><li><strong>{number(plan.actions)}</strong> lượt phân tích AI</li><li><strong>{number(plan.listings)}</strong> tin bất động sản</li><li><strong>{number(plan.memberships)}</strong> thành viên</li><li><strong>{number(plan.key_families)}</strong> nhóm khóa API</li></ul></>;
    return onSelect ? <label key={plan.id} className={`subscription-plan ${selectedId===plan.id?'is-selected':''}`}><div className="subscription-plan-choice"><input type="radio" name="subscription-plan" value={plan.id} checked={selectedId===plan.id} onChange={()=>onSelect(plan.id)} disabled={disabled}/><span>Chọn {plan.name}</span></div>{content}</label> : <article key={plan.id} className={`subscription-plan ${plan.featured?'is-featured':''}`}>{content}<Link className="subscription-plan-link" href={`/demo/payment?plan=${encodeURIComponent(plan.id)}`}>Trải nghiệm gói {plan.name}</Link></article>;
  })}</div>;
}
