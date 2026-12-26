"use client";

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, formatBillion } from '../lib/api';
import CriteriaSummary from './CriteriaSummary';
import Recommendation from './Recommendation';
import { workflowBases, driftedParts, hasUnsavedWorkflow } from '../lib/workflow-drafts';
import './consultation-workflow.css';

const states = {NEEDS_CLARIFICATION:'Cần làm rõ nhu cầu',READY_TO_SEARCH:'Sẵn sàng tìm căn',PREPARING_PROPOSAL:'Đang chuẩn bị',AWAITING_SALE_REVIEW:'Chờ bạn kiểm tra',REQUIRES_REVISION:'Cần chuẩn bị lại',APPROVED_AWAITING_SHARING:'Đã duyệt · Chờ chia sẻ',SHARED_WITH_BUYER:'Đã chia sẻ',FOLLOW_UP_NEEDED:'Cần liên hệ khách',CLOSED:'Đã đóng'};
const numericFields = [['budget','Ngân sách (VNĐ)'],['bedrooms','Phòng ngủ tối thiểu'],['min_area','Diện tích tối thiểu (m²)'],['min_floor','Tầng thấp nhất'],['max_floor','Tầng cao nhất'],['property_price_cap','Trần giá nhà đã thống nhất cho ngân sách trọn gói (VNĐ)']];
const listFields = [['districts','Khu vực'],['unknown','Điểm chưa biết'],['unresolved_hard','Điều kiện bắt buộc cần làm rõ'],['unresolved_fees','Phí chưa xác định']];
const amenityLabels={pool:'Hồ bơi',park:'Công viên',school:'Trường học',gym:'Phòng tập',supermarket:'Siêu thị',parking:'Chỗ đậu xe',playground:'Khu vui chơi'};
const preferenceLabels={pool:'Ưu tiên hồ bơi',park:'Ưu tiên công viên',school:'Ưu tiên gần trường',high_floor:'Ưu tiên tầng từ 15',east:'Ưu tiên hướng Đông'};

function useCommand(savedKeys) {
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const lock = useRef(false);
  const errorRef = useRef(null);
  useEffect(()=>{if(error)errorRef.current?.focus();},[error]);
  const keys = useRef(savedKeys || new Map());
  const keyFor = (path,body) => {
    const identity = JSON.stringify([path,body]);
    if (!keys.current.has(identity)) keys.current.set(identity,crypto.randomUUID());
    return keys.current.get(identity);
  };
  const run = async task => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(''); setNotice('');
    try { await task(); }
    catch (err) { setError(err.message || 'Chưa thể lưu dữ liệu. Nội dung vừa nhập vẫn được giữ nguyên để bạn thử lại.'); }
    finally { lock.current = false; setBusy(false); }
  };
  return {busy,error,errorRef,notice,setNotice,run,keyFor,keys:keys.current};
}

export function SaleIntake({onCreated,onContinue}) {
  const [enabled,setEnabled] = useState(false);
  const [text,setText] = useState('');
  const [reference,setReference] = useState('');
  const [matches,setMatches] = useState([]);
  const [separate,setSeparate] = useState(false);
  const detailsRef=useRef(null);
  const command = useCommand();
  useEffect(()=>{let active=true; api('/sale/consultation-workflow').then(x=>{if(active)setEnabled(x.enabled);}).catch(()=>{});return()=>{active=false;};},[]);
  if (!enabled) return null;
  return <details className="consultation-intake" ref={detailsRef}>
    <summary>Bắt đầu tư vấn từ yêu cầu có sẵn</summary>
    <p>Dán nội dung khách đã trao đổi. Bản ghi ban đầu phản ánh cách hiểu của chuyên viên và cần được khách xác nhận trước khi tìm căn.</p>
    <form onSubmit={event=>{event.preventDefault();command.run(async()=>{
      const body={text,enquiry_reference:reference.trim() || null,create_separate:separate};
      const result=await api('/sale/consultations','POST',{...body,idempotency_key:command.keyFor('intake',body)});
      if(detailsRef.current)detailsRef.current.open=false;
      onCreated(result);
    });}}>
      {command.error && <p role="alert" tabIndex={-1} ref={command.errorRef}>{command.error}</p>}
      <label>Mã yêu cầu từ nguồn của bạn (không bắt buộc)<input className="staff-input" value={reference} maxLength={160} onChange={e=>{setReference(e.target.value);setMatches([]);setSeparate(false);}} /></label>
      <button className="staff-btn staff-btn-secondary" type="button" disabled={!reference.trim() || command.busy} onClick={()=>command.run(async()=>{
        const response=await api(`/sale/consultation-duplicates?reference=${encodeURIComponent(reference.trim())}`);
        setMatches(response.consultations || []);
        command.setNotice(response.consultations?.length ? 'Đã tồn tại hồ sơ tư vấn cùng mã tham chiếu. Vui lòng kiểm tra trước khi tạo mới.' : 'Chưa tìm thấy tư vấn cùng mã trong phạm vi được phép.');
      })}>Kiểm tra yêu cầu đã có</button>
      {command.notice && <p role="status">{command.notice}</p>}
      {matches.map(item=><button type="button" className="staff-btn staff-btn-secondary" key={item.id} onClick={()=>onContinue(item)}>Mở tư vấn #{item.id.slice(0,8)}</button>)}
      <label>Nội dung yêu cầu<textarea aria-label="Nội dung yêu cầu" className="staff-textarea" rows={5} required value={text} onChange={e=>setText(e.target.value)} aria-describedby="intake-limit" /></label>
      <p id="intake-limit">{text.length.toLocaleString('vi-VN')} / 12.000 ký tự. Nếu nội dung dài hơn giới hạn, hãy giữ bản gốc và chắt lọc các ý chính; hệ thống không tự động rút ngắn nội dung.</p>
      <label className="consultation-check"><input type="checkbox" checked={separate} onChange={e=>setSeparate(e.target.checked)} />Tạo tư vấn riêng, kể cả khi có yêu cầu cùng mã</label>
      <button className="staff-btn staff-btn-primary" disabled={command.busy || !text.trim() || text.length>12000}>{command.busy?'Đang lưu…':'Tạo tư vấn'}</button>
    </form>
  </details>;
}

export default function ConsultationWorkflow({conversationId,onChanged,draftStore,draftScope='legacy'}) {
  const draftKey=JSON.stringify([draftScope,conversationId]);
  const cached=useRef(draftStore?.get(draftKey));
  const [enabled,setEnabled]=useState(null);
  const [dirty,setDirty]=useState(cached.current?.dirty || false);
  const dirtyParts=useRef(new Set(cached.current?.dirtyParts || (cached.current?.dirty?['profile','draft']:[])));
  const bases=useRef(cached.current?.bases || {});
  const baseValues=useRef(cached.current?.baseValues || {});
  const [conflicts,setConflicts]=useState([]);
  const markDirty=part=>{dirtyParts.current.add(part);setDirty(true);};
  const clearDirty=(...parts)=>{parts.forEach(part=>dirtyParts.current.delete(part));setDirty(dirtyParts.current.size>0);};
  const [data,setData] = useState(null);
  const [profile,setProfile] = useState(cached.current?.profile || {});
  const [loadError,setLoadError] = useState('');
  const [note,setNote] = useState(cached.current?.note ?? '');
  const [question,setQuestion] = useState(cached.current?.question ?? '');
  const [source,setSource] = useState(cached.current?.source ?? 'PHONE');
  const [agreement,setAgreement] = useState(cached.current?.agreement ?? '');
  const [introduction,setIntroduction] = useState(cached.current?.introduction ?? '');
  const [unitIds,setUnitIds] = useState(cached.current?.unitIds ?? []);
  const [reason,setReason] = useState(cached.current?.reason ?? '');
  const [replacement,setReplacement] = useState(cached.current?.replacement ?? '');
  const [candidates,setCandidates] = useState([]);
  const [candidateLoaded,setCandidateLoaded] = useState(false);
  const [expiry,setExpiry] = useState(cached.current?.expiry ?? '');
  const [shareLink,setShareLink] = useState('');
  const [deliveryAt,setDeliveryAt] = useState(cached.current?.deliveryAt ?? '');
  const [deliveryChannel,setDeliveryChannel] = useState(cached.current?.deliveryChannel ?? 'MANUAL_MESSAGE');
  const [deliveryNote,setDeliveryNote] = useState(cached.current?.deliveryNote ?? '');
  const [followUpNotes,setFollowUpNotes] = useState(cached.current?.followUpNotes ?? {});
  const [outcomeState,setOutcomeState] = useState(cached.current?.outcomeState ?? 'PAUSED');
  const [outcomeReason,setOutcomeReason] = useState(cached.current?.outcomeReason ?? 'MANUAL_CONTINUATION');
  const [outcomeNote,setOutcomeNote] = useState(cached.current?.outcomeNote ?? '');
  const [reopenReviewed,setReopenReviewed] = useState(cached.current?.reopenReviewed ?? false);
  const generation = useRef(0);
  const command = useCommand(cached.current?.keys);
  const load = useCallback(async()=>{
    const request=++generation.current;
    try {
      const result=await api(`/conversations/${conversationId}/workflow`,'GET',undefined,undefined,'SALE');
      if(request!==generation.current)return;
      setData(result);setLoadError('');
      const next=workflowBases(result);
      setConflicts(driftedParts(bases.current,next,dirtyParts.current));
      for(const part of Object.keys(next))if(!dirtyParts.current.has(part))bases.current[part]=next[part];
      if(!dirtyParts.current.has('profile')){
        const value=result.proposal?.profile || result.requirement?.profile || {budget_basis:'UNKNOWN',budget_limit:'UNKNOWN'};
        baseValues.current.profile=value;setProfile(value);
      }
      if(!dirtyParts.current.has('draft')){
        const value={introduction:result.draft?.introduction || '',unitIds:(result.draft?.items || []).map(item=>item.unit_id),reason:''};
        baseValues.current.draft=value;setIntroduction(value.introduction);setUnitIds(value.unitIds);setReason('');
      }
    }catch(err){if(request===generation.current && err.status!==404)setLoadError(err.message);}
  },[conversationId]);
  useEffect(()=>{
    if(data)draftStore?.set(draftKey,{profile,note,question,source,agreement,introduction,unitIds,reason,replacement,expiry,deliveryAt,deliveryChannel,deliveryNote,followUpNotes,outcomeState,outcomeReason,outcomeNote,reopenReviewed,dirty,dirtyParts:[...dirtyParts.current],bases:{...bases.current},baseValues:{...baseValues.current},keys:command.keys});
  },[data,draftStore,draftKey,profile,note,question,source,agreement,introduction,unitIds,reason,replacement,expiry,deliveryAt,deliveryChannel,deliveryNote,followUpNotes,outcomeState,outcomeReason,outcomeNote,reopenReviewed,dirty]);
  useEffect(()=>{
    if(JSON.stringify(profile)===JSON.stringify(baseValues.current.profile))clearDirty('profile');
    if(JSON.stringify({introduction,unitIds,reason})===JSON.stringify(baseValues.current.draft))clearDirty('draft');
  },[profile,introduction,unitIds,reason]);
  useEffect(()=>{const warn=e=>{if(dirty || (draftStore && hasUnsavedWorkflow(draftStore))){e.preventDefault();e.returnValue='';}};window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn);},[dirty,draftStore]);
  useEffect(()=>{let active=true;api('/sale/consultation-workflow').then(x=>{if(active){setEnabled(x.enabled);if(x.enabled)load(true);}}).catch(err=>{if(active)setLoadError(err.message);});return()=>{active=false;++generation.current;};},[load]);
  const post=async(path,body)=>api(`/conversations/${conversationId}${path}`,'POST',{...body,idempotency_key:command.keyFor(path,body)},undefined,'SALE');
  const refresh=async()=>{await load(false,true);onChanged?.();};
  if(enabled===false)return null;
  if(loadError)return <p role="alert">{loadError} <button type="button" onClick={()=>load(true)}>Tải lại tư vấn</button></p>;
  if(!data)return <p role="status">Đang tải hồ sơ tư vấn…</p>;
  const meta=data.conversation;
  const draft=data.draft;
  const readonly=meta.status==='CLOSED';
  return <section className="consultation-workflow" aria-label="Chuẩn bị và duyệt tư vấn" onChangeCapture={event=>markDirty(event.target.closest('[data-draft-part]')?.dataset.draftPart || 'other')}>
    <header><h3>Hồ sơ tư vấn</h3><p role="status">{data.business_status.state==='PAUSED'?'Đã tạm dừng':states[data.business_status.state] || 'Đang tư vấn'}</p><button className="staff-btn staff-btn-secondary staff-btn-sm" type="button" disabled={command.busy} onClick={()=>load()}>Kiểm tra cập nhật</button></header>
    {command.error && <p className="consultation-error" role="alert" tabIndex={-1} ref={command.errorRef}>{command.error}</p>}
    {command.notice && <p role="status">{command.notice}</p>}
    {dirty && <p role="status">Dữ liệu chưa lưu được bảo lưu khi bạn chuyển đổi hội thoại trong phiên làm việc. Tải lại trình duyệt hoặc rời trang sẽ làm mất các nội dung này.</p>}
    {conflicts.length>0 && <div className="consultation-error" role="alert">
      <p>Hồ sơ đã thay đổi ở phiên khác. Nội dung chưa lưu vẫn được giữ; cần đối chiếu bản mới trước khi tiếp tục.</p>
      {conflicts.map(part=><button key={part} type="button" className="staff-btn staff-btn-secondary" disabled={command.busy} onClick={()=>{clearDirty(part);if(part==='agreement'){setNote('');setAgreement('');}if(part==='outcome'){setOutcomeNote('');setReopenReviewed(false);}if(part==='sharing')setExpiry('');if(part==='delivery'){setDeliveryAt('');setDeliveryNote('');}load();}}>
        {({profile:'Bỏ sửa nhu cầu và tải bản mới',draft:'Bỏ sửa bản nháp và tải bản mới',agreement:'Bỏ ghi nhận đồng ý và tải bản mới',outcome:'Bỏ ghi nhận kết quả và tải bản mới',sharing:'Bỏ thông tin chia sẻ và tải bản mới',delivery:'Bỏ ghi nhận gửi và tải bản mới'})[part]}
      </button>)}
    </div>}
    {data.outdated_reason && <p role="alert" className="consultation-error">{data.outdated_reason} Bản đã duyệt được giữ để đối chiếu. Chuẩn bị và duyệt bản mới trước khi chia sẻ kết quả hiện tại.</p>}
    <details><summary>{readonly?'Mở lại tư vấn':'Tạm dừng hoặc đóng tư vấn'}</summary>
      {data.outcome?.note && <p>Ghi nhận trước đây: {data.outcome.note}</p>}
      <p>{readonly?'Kiểm tra lại nhu cầu và kho nhà. Sau khi mở lại, cần khách xác nhận nhu cầu trước khi tìm căn; lịch sử vẫn được giữ.':'Ghi rõ lý do và kế hoạch xử lý tiếp theo. Lưu ý: Đóng tư vấn không đồng nghĩa với việc khách hàng đã hoàn tất giao dịch.'}</p>
      <form data-draft-part="outcome" onSubmit={e=>{e.preventDefault();command.run(async()=>{
        await post(readonly?'/reopen':'/outcome',readonly?{version:meta.version,reviewed_current_needs_and_inventory:reopenReviewed,note:outcomeNote}:{version:meta.version,state:outcomeState,reason:outcomeReason,note:outcomeNote});
        clearDirty('outcome');setOutcomeNote('');setReopenReviewed(false);await load(true);onChanged?.();command.setNotice(readonly?'Đã mở lại. Cần xác nhận nhu cầu mới.':'Đã ghi nhận trạng thái và lý do.');
      });}}><fieldset disabled={command.busy || conflicts.includes('outcome')}><legend>{readonly?'Điều kiện mở lại':'Kết quả tư vấn'}</legend>
        {readonly?<label className="consultation-check"><input type="checkbox" checked={reopenReviewed} onChange={e=>setReopenReviewed(e.target.checked)} required />Tôi đã kiểm tra nhu cầu và tình trạng kho nhà hiện tại</label>:<>
          <label>Trạng thái<select className="staff-input" value={outcomeState} onChange={e=>setOutcomeState(e.target.value)}><option value="PAUSED">Tạm dừng</option><option value="CLOSED">Đóng tư vấn</option></select></label>
          <label>Lý do<select className="staff-input" value={outcomeReason} onChange={e=>setOutcomeReason(e.target.value)}><option value="MANUAL_CONTINUATION">Tiếp tục qua kênh thủ công</option><option value="USEFUL_SHORTLIST">Danh sách đề xuất hữu ích</option><option value="NO_MATCH">Không có căn phù hợp</option><option value="WITHDRAWN">Khách rút yêu cầu</option><option value="UNREACHABLE">Chưa liên hệ được khách</option></select></label>
        </>}
        <label>Ghi chú và bước tiếp theo<textarea className="staff-textarea" required minLength={10} maxLength={1000} value={outcomeNote} onChange={e=>setOutcomeNote(e.target.value)} /></label>
        <button className="staff-btn staff-btn-secondary" disabled={readonly && !reopenReviewed}>{readonly?'Mở lại và yêu cầu xác nhận mới':'Lưu trạng thái tư vấn'}</button>
      </fieldset></form>
    </details>
    {data.follow_ups.length>0 && <section className="consultation-follow-up"><h4>Việc cần xử lý cho khách</h4>{data.follow_ups.map(item=><div key={item.id}>
      <p>{({CALLBACK:'Khách yêu cầu gọi lại',INTEREST:'Khách quan tâm căn',QUESTION:'Khách có câu hỏi'})[item.kind] || 'Cần trao đổi với khách'}{item.unit_id?` · ${item.unit_id}`:''}</p>
      {item.phone && <a href={`tel:${item.phone}`}>{item.phone}</a>}
      {item.consent_at && <p>Khách đồng ý gọi lại về nhu cầu tìm nhà · {new Date(item.consent_at).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})}</p>}
      {item.message && <p>{item.message}</p>}
      <form data-draft-part={`followUp-${item.id}`} onSubmit={e=>{e.preventDefault();command.run(async()=>{await post(`/follow-ups/${item.id}/complete`,{note:followUpNotes[item.id] || ''});clearDirty(`followUp-${item.id}`);setFollowUpNotes({...followUpNotes,[item.id]:''});await refresh();command.setNotice('Đã ghi nhận việc xử lý. Điều này không xác nhận khách đã mua nhà.');})}}>
        <label>Ghi chú xử lý<textarea className="staff-textarea" required minLength={10} maxLength={1000} value={followUpNotes[item.id] || ''} onChange={e=>setFollowUpNotes({...followUpNotes,[item.id]:e.target.value})} /></label>
        <button className="staff-btn staff-btn-secondary" disabled={command.busy}>Ghi nhận đã xử lý</button>
      </form>
    </div>)}</section>}
    <details><summary>Nội dung từ yêu cầu ban đầu</summary><p className="consultation-original">{data.intake.intake}</p></details>
    <details><summary>Hỏi khách để làm rõ nhu cầu</summary>
      <p>Câu hỏi được gửi vào hội thoại. Việc gửi câu hỏi không thay thế xác nhận nhu cầu của khách.</p>
      <form data-draft-part="question" onSubmit={e=>{e.preventDefault();command.run(async()=>{
        const body={text:question.trim()};
        await api(`/conversations/${conversationId}/messages`,'POST',{...body,client_message_id:command.keyFor('clarification',body)},undefined,'SALE');
        clearDirty('question');setQuestion('');onChanged?.();command.setNotice('Đã gửi câu hỏi vào hội thoại. Chờ khách trả lời trước khi xác nhận điều kiện còn thiếu.');
      });}}><fieldset disabled={command.busy || readonly}><legend>Câu hỏi cần khách trả lời</legend>
        <label>Nội dung cần làm rõ<textarea className="staff-textarea" required maxLength={2000} value={question} onChange={e=>setQuestion(e.target.value)} /></label>
        <button className="staff-btn staff-btn-secondary" disabled={!question.trim()}>Gửi câu hỏi cho khách</button>
      </fieldset></form>
    </details>
    <details open={!data.requirement}><summary>{data.proposal?'Kiểm tra bản nhu cầu đang chờ xác nhận':'Nhu cầu và điểm cần làm rõ'}</summary>
      {data.requirement && <><CriteriaSummary profile={data.requirement.profile} /><p>Phiên bản {data.requirement.version} · {data.requirement.confirmation_kind==='SALE_REVIEW'?'Sale duyệt nhu cầu khi gửi nhà':data.requirement.confirmation_kind==='SALE_EXTERNAL'?'Sale ghi nhận khách đồng ý ngoài hệ thống':data.requirement.confirmation_kind==='BUYER_IN_APP'?'Khách xác nhận trong hội thoại':'Bản ghi xác nhận trước đây'}</p></>}
      <form data-draft-part="profile" onSubmit={e=>{e.preventDefault();command.run(async()=>{
        if(conflicts.includes('profile'))return;
        await post('/criteria/patch',{...bases.current.profile,patch:profile,source_message_seq:meta.last_message_seq});clearDirty('profile');
        await refresh();command.setNotice('Đã đề xuất nhu cầu. Chỉ xác nhận khi khách đã đồng ý.');
      });}}>
        <fieldset disabled={command.busy || readonly || conflicts.includes('profile')}><legend>Đề xuất hoặc sửa cách hiểu</legend>
          <h4>Ngân sách và yêu cầu về nhà</h4>
          {numericFields.filter(([key])=>key!=='property_price_cap' || profile.budget_basis==='ALL_IN').map(([key,label])=><label key={key}>{label}<input className="staff-input" type="number" aria-label={label} min={key==='bedrooms' || key.includes('floor')?0:1} step={key==='min_area'?'any':1} value={profile[key]??''} onChange={e=>setProfile({...profile,[key]:e.target.value===''?null:Number(e.target.value)})} />{(key==='budget' || key==='property_price_cap') && profile[key] && <span>{formatBillion(profile[key])}</span>}</label>)}
          <label>Ngân sách bao gồm<select className="staff-input" value={profile.budget_basis || 'UNKNOWN'} onChange={e=>setProfile({...profile,budget_basis:e.target.value,property_price_cap:null})}><option value="UNKNOWN">Chưa rõ</option><option value="PROPERTY_PRICE">Chỉ giá nhà</option><option value="ALL_IN">Trọn gói, gồm chi phí mua</option></select></label>
          <label>Giới hạn ngân sách<select className="staff-input" value={profile.budget_limit || 'UNKNOWN'} onChange={e=>setProfile({...profile,budget_limit:e.target.value})}><option value="UNKNOWN">Chưa rõ</option><option value="FIRM">Không vượt giới hạn</option><option value="FLEXIBLE">Có thể trao đổi thêm</option></select></label>
          <details><summary>Loại nhà, hướng và tiện ích</summary>
            <label>Loại nhà<select className="staff-input" value={profile.property_type || ''} onChange={e=>setProfile({...profile,property_type:e.target.value || null})}><option value="">Chưa xác định</option><option value="APARTMENT">Căn hộ</option><option value="HOUSE">Nhà riêng</option></select></label>
            {profile.property_type==='HOUSE' && <label>Số tầng nhà tối thiểu<input className="staff-input" type="number" min={1} max={80} value={profile.min_storeys??''} onChange={e=>setProfile({...profile,min_storeys:e.target.value?Number(e.target.value):null})} /></label>}
            <label>Hướng cần đáp ứng<select className="staff-input" value={profile.balcony || ''} onChange={e=>setProfile({...profile,balcony:e.target.value || null})}><option value="">Không yêu cầu</option>{Object.entries({N:'Bắc',S:'Nam',E:'Đông',W:'Tây',NE:'Đông Bắc',NW:'Tây Bắc',SE:'Đông Nam',SW:'Tây Nam'}).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
            <label>Mã dự án cần đáp ứng (mỗi dòng một mã)<textarea className="staff-textarea" rows={2} value={(profile.project_ids || []).join('\n')} onChange={e=>setProfile({...profile,project_ids:e.target.value.split('\n')})} onBlur={()=>setProfile(p=>({...p,project_ids:(p.project_ids || []).map(x=>x.trim()).filter(Boolean)}))} /></label>
            <fieldset><legend>Tiện ích bắt buộc (tối đa 3)</legend>{Object.entries(amenityLabels).map(([key,label])=><label className="consultation-check" key={key}><input type="checkbox" checked={(profile.must_amenities || []).includes(key)} disabled={(profile.must_amenities || []).length>=3 && !profile.must_amenities.includes(key)} onChange={e=>setProfile({...profile,must_amenities:e.target.checked?[...(profile.must_amenities || []),key]:(profile.must_amenities || []).filter(x=>x!==key)})} />{label}</label>)}</fieldset>
            <fieldset><legend>Ưu tiên có thể trao đổi</legend>{Object.entries(preferenceLabels).map(([key,label])=><label className="consultation-check" key={key}><input type="checkbox" checked={(profile.preferences || []).includes(key)} onChange={e=>setProfile({...profile,preferences:e.target.checked?[...(profile.preferences || []),key]:(profile.preferences || []).filter(x=>x!==key)})} />{label}</label>)}</fieldset>
          </details>
          <details><summary>Giả định vay mua nhà</summary><p>Chỉ dùng để minh họa. Cần trao đổi điều kiện thực tế với ngân hàng; đây không phải phê duyệt khoản vay.</p>
            <label className="consultation-check"><input type="checkbox" checked={!!profile.loan_requested} onChange={e=>setProfile({...profile,loan_requested:e.target.checked})} />Khách muốn xem minh họa vay</label>
            {profile.loan_requested && [['cash','Vốn tự có (VNĐ)',0,100000000000],['annual_rate_pct','Lãi suất giả định (%/năm)',0,30],['months','Thời hạn giả định (tháng)',1,480]].map(([key,label,min,max])=><label key={key}>{label}<input className="staff-input" type="number" step={key==='annual_rate_pct'?'any':1} min={min} max={max} value={profile[key]??''} onChange={e=>setProfile({...profile,[key]:e.target.value?Number(e.target.value):null})} /></label>)}
          </details>
          <h4>Khu vực và điểm cần làm rõ</h4>
          {listFields.map(([key,label])=><label key={key}>{label} (mỗi dòng một mục)<textarea className="staff-textarea" rows={2} value={(profile[key] || []).join('\n')} onChange={e=>setProfile({...profile,[key]:e.target.value.split('\n')})} onBlur={()=>setProfile(p=>({...p,[key]:(p[key] || []).map(x=>x.trim()).filter(Boolean)}))} /></label>)}
          <button className="staff-btn staff-btn-primary">{command.busy?'Đang lưu…':'Đề xuất nhu cầu để khách xác nhận'}</button>
        </fieldset>
      </form>
      {data.proposal && <><h4>Nhu cầu đang chờ xác nhận</h4><CriteriaSummary profile={data.proposal.profile} />
        <details><summary>Ghi nhận khách đã đồng ý qua kênh bên ngoài</summary>
          <p>Đây là bằng chứng khách đồng ý, không phải xác nhận thay cho cách hiểu của Sale.</p>
          <form data-draft-part="agreement" onSubmit={e=>{e.preventDefault();command.run(async()=>{
            const base=bases.current.agreement;
            await post('/criteria/external-confirm',{ticket_version:base.ticket_version,proposal_id:base.proposal_id,proposal_version:base.proposal_version,source,note,agreement_at:new Date(agreement).toISOString()});
            clearDirty('agreement');setNote('');setAgreement('');await refresh();command.setNotice('Đã ghi nhận nguồn và thời gian khách đồng ý.');
          });}}><fieldset disabled={command.busy || readonly || conflicts.includes('agreement')}><legend>Bằng chứng đồng ý</legend>
            <label>Kênh trao đổi<select className="staff-input" value={source} onChange={e=>setSource(e.target.value)}><option value="PHONE">Điện thoại</option><option value="IN_PERSON">Trao đổi trực tiếp</option><option value="CUSTOMER_MESSAGE">Tin nhắn của khách</option><option value="OTHER">Kênh khác</option></select></label>
            <label>Thời gian khách đồng ý<input className="staff-input" type="datetime-local" required value={agreement} onChange={e=>setAgreement(e.target.value)} /></label>
            <label>Nội dung đã thống nhất<textarea aria-label="Nội dung đã thống nhất" className="staff-textarea" rows={3} required minLength={10} maxLength={1000} value={note} onChange={e=>setNote(e.target.value)} /></label>
            <button className="staff-btn staff-btn-primary">Ghi nhận khách đã đồng ý</button>
          </fieldset></form>
        </details></>}
    </details>
    <section className="consultation-review"><h4>Chuẩn bị đề xuất</h4><p>Tìm căn thủ công trong kho dữ liệu. Thao tác này không gọi AI và không trừ hạn mức phân tích.</p>
      <p role="status">{readonly?'Mở lại tư vấn và ghi nhận xác nhận mới trước khi chuẩn bị.':data.proposal?'Khách cần đồng ý bản nhu cầu đang chờ xác nhận.':!meta.requirement_version?'Đề xuất nhu cầu và ghi nhận khách đã đồng ý trước khi tìm căn.':draft?.status==='EDITABLE'?'Kiểm tra các căn và lưu chỉnh sửa trước khi duyệt.':data.publication && !data.outdated_reason?'Bản đã duyệt. Tiếp tục chia sẻ hoặc xử lý phản hồi bên dưới.':'Có thể tìm lại từ nhu cầu đã xác nhận.'}</p>
      <button type="button" className="staff-btn staff-btn-primary" disabled={command.busy || readonly || !meta.requirement_version || !!data.proposal} onClick={()=>command.run(async()=>{
        await post('/assistant-runs',{ticket_version:meta.ticket_version,requirement_version:meta.requirement_version});await refresh();
        command.setNotice('Đã chuẩn bị bản nháp riêng. Kiểm tra thông tin trước khi duyệt.');
      })}>Tìm căn theo nhu cầu đã xác nhận</button>
      {draft && <><p>Bản nháp · {draft.items.length} căn · {draft.status==='STALE'?'Đã cũ, cần tìm lại':draft.status==='SENT'?'Đã duyệt':'Chỉ bạn thấy'}</p>
        <details open={draft.status!=='SENT'}><summary>{draft.status==='SENT'?'Xem lại bản đã duyệt':'Kiểm tra và chỉnh bản nháp'}</summary><form data-draft-part="draft" onSubmit={e=>{e.preventDefault();command.run(async()=>{
          if(conflicts.includes('draft'))return;
          const base=bases.current.draft;
          const body={version:base.version,unit_ids:unitIds,introduction,reason};
          await api(`/conversations/${conversationId}/drafts/${base.id}`,'PUT',{...body,idempotency_key:command.keyFor(`edit-draft:${base.id}`,body)},undefined,'SALE');clearDirty('draft');await refresh();
          command.setNotice('Đã lưu bản nháp chỉnh sửa.');
        });}}><fieldset disabled={command.busy || readonly || draft.status!=='EDITABLE' || conflicts.includes('draft')}><legend>Kiểm tra và chỉnh bản nháp</legend>
          {unitIds.map((id,index)=>{const item=draft.items.find(x=>x.unit_id===id) || candidates.find(x=>x.id===id);return <div className="consultation-candidate" key={id}>
            {item?.unit_id?<Recommendation item={item} current={draft.status!=='STALE'} />:<p>{item?.title || id} · {formatBillion(item?.price)}</p>}
            <div className="consultation-actions"><button className="staff-btn staff-btn-secondary staff-btn-sm" type="button" disabled={index===0} onClick={()=>{markDirty('draft');setUnitIds(ids=>{const next=[...ids];[next[index-1],next[index]]=[next[index],next[index-1]];return next;});}}>Ưu tiên cao hơn</button><button className="staff-btn staff-btn-secondary staff-btn-sm" type="button" onClick={()=>{markDirty('draft');setUnitIds(unitIds.filter(x=>x!==id));}}>Bỏ căn này</button></div>
          </div>;})}
          {unitIds.length===0 && <p>Chưa có căn đáp ứng. Chỉ duyệt đánh giá không có kết quả khi kho nhà thực sự không có căn hợp lệ; không tự nới điều kiện.</p>}
          <button type="button" className="staff-btn staff-btn-secondary" onClick={()=>command.run(async()=>{const response=await api(`/conversations/${conversationId}/manual-candidates`,'GET',undefined,undefined,'SALE');setCandidates(response.properties);setCandidateLoaded(true);})}>Xem căn khác đủ điều kiện</button>
          {candidateLoaded && <label>Thêm hoặc thay căn<select className="staff-input" value={replacement} onChange={e=>setReplacement(e.target.value)}><option value="">Chọn căn trong kho đủ điều kiện</option>{candidates.filter(x=>!unitIds.includes(x.id)).map(x=><option key={x.id} value={x.id}>{x.title || x.id} · {formatBillion(x.price)}</option>)}</select><button className="staff-btn staff-btn-secondary" type="button" disabled={!replacement || unitIds.length>=3} onClick={()=>{markDirty('draft');setUnitIds([...unitIds,replacement]);setReplacement('');}}>Thêm vào bản nháp</button></label>}
          <label>Lời tư vấn<textarea aria-label="Lời tư vấn" className="staff-textarea" rows={3} maxLength={1000} value={introduction} onChange={e=>setIntroduction(e.target.value)} /></label>
          <label>Lý do chỉnh sửa<textarea aria-label="Lý do chỉnh sửa" className="staff-textarea" rows={2} required maxLength={1000} value={reason} onChange={e=>setReason(e.target.value)} /></label>
          <button className="staff-btn staff-btn-secondary">Lưu thay đổi bản nháp</button>
        </fieldset></form>
        <button type="button" className="staff-btn staff-btn-primary" disabled={command.busy || readonly || draft.status!=='EDITABLE' || !!data.proposal || conflicts.includes('draft') || introduction!==draft.introduction || JSON.stringify(unitIds)!==JSON.stringify(draft.items.map(x=>x.unit_id))} onClick={()=>command.run(async()=>{
          await post(`/drafts/${draft.id}/approve-send`,{version:draft.version,ticket_version:meta.ticket_version});await refresh();command.setNotice('Đã duyệt và đăng bản tư vấn trong hội thoại.');
        })}>Duyệt và đăng vào hội thoại</button></details>
      </>}
    </section>
    {data.publication && <section className="consultation-sharing"><h4>Chia sẻ bản tư vấn đã duyệt</h4>
      <p>Duyệt chỉ đăng bản tư vấn vào hội thoại. Ghi nhận việc gửi và việc mở liên kết riêng biệt.</p>
      <p>Bất kỳ ai có liên kết đều có thể mở xem bản tư vấn. Vui lòng chỉ chia sẻ liên kết cho đúng người nhận được cấp quyền.</p>
      {data.sharing?.link_max_days>0 ? <form data-draft-part="sharing" onSubmit={e=>{e.preventDefault();command.run(async()=>{
        const result=await post(`/publications/${data.publication.id}/share`,{ticket_version:meta.ticket_version,expires_at:new Date(expiry).toISOString()});
        const origin=result.host && result.host!==window.location.hostname ? `https://${result.host}` : window.location.origin;
        const url=new URL('/result',origin);if(result.agency_slug)url.searchParams.set('agency',result.agency_slug);url.hash=new URLSearchParams({token:result.token}).toString();
        setShareLink(url.toString());clearDirty('sharing');await refresh();command.setNotice('Đã tạo liên kết riêng. Chưa ghi nhận gửi cho khách.');
      });}}><label>Thời điểm liên kết hết hạn<input className="staff-input" type="datetime-local" required value={expiry} onChange={e=>setExpiry(e.target.value)} /></label>
      <p>Thời hạn tối đa theo cấu hình đơn vị: {data.sharing.link_max_days} ngày. Liên kết mới thay thế liên kết trước.</p>
      <button className="staff-btn staff-btn-secondary" disabled={command.busy || readonly || !!data.outdated_reason || conflicts.includes('sharing')}>Tạo hoặc cấp lại liên kết riêng</button></form> : <p>Chưa cấu hình chính sách thời hạn liên kết. Người quản trị cần thiết lập trước khi chia sẻ.</p>}
      {shareLink && <><label>Liên kết riêng<input className="staff-input" readOnly value={shareLink} onFocus={e=>e.target.select()} /></label><button type="button" className="staff-btn staff-btn-secondary" disabled={command.busy || readonly || !!data.outdated_reason} onClick={()=>command.run(async()=>{await navigator.clipboard.writeText(shareLink);command.setNotice('Đã sao chép liên kết. Chỉ gửi cho người được phép xem.');})}>Sao chép liên kết riêng</button></>}
      {data.sharing?.expires_at && <><p>Liên kết hết hạn: {new Date(data.sharing.expires_at).toLocaleString('vi-VN')}</p><button type="button" className="staff-btn staff-btn-secondary" disabled={command.busy} onClick={()=>command.run(async()=>{await post(`/publications/${data.publication.id}/revoke-link`,{ticket_version:meta.ticket_version});setShareLink('');await refresh();command.setNotice('Đã thu hồi liên kết. Bản đã duyệt vẫn được giữ trong hội thoại.');})}>Thu hồi liên kết riêng</button></>}
      <p>{data.sharing?.delivered_at?`Đã ghi nhận gửi: ${new Date(data.sharing.delivered_at).toLocaleString('vi-VN')}`:'Chưa ghi nhận gửi cho khách.'}</p>
      <p>{data.sharing?.opened_at?`Liên kết đã được mở lúc: ${new Date(data.sharing.opened_at).toLocaleString('vi-VN')}. Thông tin này ghi nhận lượt truy cập, không đo lường mức độ hài lòng của khách hàng.`:'Chưa ghi nhận mở liên kết.'}</p>
      <details><summary>Ghi nhận bạn đã gửi qua kênh thủ công</summary><form data-draft-part="delivery" onSubmit={e=>{e.preventDefault();command.run(async()=>{
        await post(`/publications/${data.publication.id}/delivery`,{ticket_version:meta.ticket_version,channel:deliveryChannel,note:deliveryNote,delivered_at:new Date(deliveryAt).toISOString()});clearDirty('delivery');await refresh();command.setNotice('Đã lưu bằng chứng gửi qua kênh bạn chọn.');
      });}}><fieldset disabled={command.busy || readonly || !!data.outdated_reason || conflicts.includes('delivery')}><legend>Thông tin gửi thực tế</legend>
        <label>Kênh gửi<select className="staff-input" value={deliveryChannel} onChange={e=>setDeliveryChannel(e.target.value)}><option value="MANUAL_MESSAGE">Tin nhắn do bạn gửi</option><option value="PHONE">Điện thoại</option><option value="IN_PERSON">Trao đổi trực tiếp</option></select></label>
        <label>Thời gian đã gửi<input className="staff-input" type="datetime-local" required value={deliveryAt} onChange={e=>setDeliveryAt(e.target.value)} /></label>
        <label>Ghi chú gửi thực tế<textarea className="staff-textarea" required minLength={10} maxLength={1000} value={deliveryNote} onChange={e=>setDeliveryNote(e.target.value)} /></label>
        <button className="staff-btn staff-btn-primary">Lưu ghi nhận đã gửi</button>
      </fieldset></form></details>
    </section>}
  </section>;
}
