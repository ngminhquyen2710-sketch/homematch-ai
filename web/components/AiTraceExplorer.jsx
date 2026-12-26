"use client";
import {useEffect, useRef, useState} from 'react';
import {api} from '../lib/api';
import {ResourceState, useMutation, useResource} from './Workspace';
import s from './AiTraceExplorer.module.css';

const time = value => value ? new Date(value).toLocaleString('vi-VN') : 'Chưa hoàn tất';
const number = value => value == null ? '—' : new Intl.NumberFormat('vi-VN', {maximumFractionDigits: 1}).format(value);

function TraceDetail({base, scope, id, close}) {
  const resource = useResource(`${base}/traces/${encodeURIComponent(id)}${scope}`), heading = useRef(null);
  const [additional,setAdditional]=useState([]),[hasMore,setHasMore]=useState(null),[moreBusy,setMoreBusy]=useState(false),[moreError,setMoreError]=useState('');
  const data = resource.data ? {...resource.data,spans:[...resource.data.spans,...additional],spans_truncated:hasMore??resource.data.spans_truncated} : null;
  async function loadMore(){if(moreBusy)return;setMoreBusy(true);setMoreError('');try{const next=await api(`${base}/traces/${encodeURIComponent(id)}${scope}${scope?'&':'?'}span_offset=${data.spans.length}`);setAdditional(a=>[...a,...next.spans]);setHasMore(next.spans_truncated);}catch(e){setMoreError(e.message);}finally{setMoreBusy(false);}}
  useEffect(() => heading.current?.focus(), [id]);
  const start = data ? new Date(data.trace.started_at).getTime() : 0;
  const duration = data ? Math.max(1, Number(data.trace.duration_ms), ...data.spans.map(span => new Date(span.started_at).getTime()-start+Number(span.duration_ms))) : 1;
  const [expanded, setExpanded] = useState(null);
  return <section className={s.detail} aria-labelledby="trace-detail-title"><header><div><h3 ref={heading} tabIndex={-1} id="trace-detail-title">Đường đi của một lượt AI</h3><code>{id}</code></div><button onClick={close}>Đóng chi tiết</button></header><ResourceState resource={resource}/>{data && <>
    <p>{data.trace.operation} · {data.trace.outcome} · {number(data.trace.duration_ms)} ms · {time(data.trace.started_at)}</p>
    <div className={s.timeline} role="list" aria-label="Các span theo thời gian">{data.spans.map(span => {
      const offset = Math.max(0,new Date(span.started_at).getTime()-start)/duration*100;
      const width = Math.max(.6,Number(span.duration_ms)/duration*100);
      return <div role="listitem" key={span.id} className={s.span}><button aria-expanded={expanded===span.id} onClick={()=>setExpanded(expanded===span.id?null:span.id)}><strong>{span.operation}</strong><small>{span.service} · {number(span.duration_ms)} ms · {span.outcome}</small></button><div className={s.track}><span style={{left:`${offset}%`,width:`${Math.min(width,100-offset)}%`}} className={span.outcome==='ERROR'?s.failed:''}/></div>{expanded===span.id&&<div className={s.spanData}><dl><div><dt>Span</dt><dd><code>{span.id}</code></dd></div><div><dt>Span cha</dt><dd><code>{span.parent_id||'Gốc'}</code></dd></div></dl><pre>{JSON.stringify(span.attributes,null,2)}</pre></div>}</div>;
    })}</div>{(hasMore??data.spans_truncated)&&<button onClick={loadMore} disabled={moreBusy}>{moreBusy?'Đang tải spans…':'Tải thêm spans của trace'}</button>}{moreError&&<p role="alert">{moreError}</p>}{!data.spans.length&&<p>Chưa có span được lưu. Thu thập là best effort; kiểm tra hóa đơn nhà cung cấp riêng.</p>}
    <h4>Bằng chứng gọi nhà cung cấp</h4><div className={s.scroll}><table><thead><tr><th>Model / lần gọi</th><th>Kết quả</th><th>Tokens vào / ra</th><th>Chi phí đo được</th></tr></thead><tbody>{data.attempts.map(attempt=>{const receipt=data.receipts?.find(r=>r.id===attempt.id);return <tr key={attempt.id}><td>{attempt.model}<small><code>{attempt.id}</code></small>{receipt?.job_id&&<small>Job: <code>{receipt.job_id}</code></small>}</td><td>{attempt.state}</td><td>{number(attempt.input_tokens)} / {number(attempt.output_tokens)}</td><td>{receipt?.cost_coverage==='KNOWN'?`${new Intl.NumberFormat('vi-VN',{maximumFractionDigits:6}).format(receipt.actual_cost_microunits/1000000)} ${receipt.currency}`:'Chưa đủ bằng chứng'}{receipt&&<small>{receipt.payer} · giá <code>{receipt.price_id}</code></small>}</td></tr>;})}</tbody></table></div>{!data.attempts.length&&<p>Không có lần gọi nhà cung cấp gắn với trace này.</p>}
    <button onClick={()=>download(`trace-${id}.json`,data)}>Tải trace đã che dữ liệu</button><p className={s.note}>Prompt, phản hồi tự do và thông tin riêng được che trước khi lưu. Hóa đơn nhà cung cấp và credits được giữ độc lập với logs.</p>
  </>}</section>;
}

function download(name, data) {
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  const anchor=document.createElement('a');anchor.href=url;anchor.download=name;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function LogSettings({base,scope,policy,history,reload,onNotice}) {
  const [form,setForm]=useState({...policy,reason:''}), mutation=useMutation(reload);
  const update=(key,value)=>setForm({...form,[key]:value});
  async function save(e){e.preventDefault();const result=await mutation.run(()=>api(base+'/settings'+scope,'PATCH',{version:policy.version,collection_enabled:form.collection_enabled,retention_days:form.retention_days,payload_days:form.payload_days,reason:form.reason}));if(result)onNotice('Đã lưu cấu hình logs phiên bản '+result.policy.version+'.');}
  async function expire(){const result=await mutation.run(()=>api(base+'/expire'+scope,'POST',{}));if(result)onNotice(`Đã xóa ${number(result.traces_deleted)} trace hết hạn và xóa thuộc tính của ${number(result.payloads_cleared)} span.`);}
  return <details className={s.settings}><summary>Thu thập & thời hạn lưu · phiên bản {policy.version}</summary><form onSubmit={save}><label>Thu thập trace mới<select value={String(form.collection_enabled)} onChange={e=>update('collection_enabled',e.target.value==='true')}><option value="true">Bật — dữ liệu đã che</option><option value="false">Tắt thu thập</option></select></label><label>Lưu trace (ngày)<input type="number" required min="1" max="90" value={form.retention_days} onChange={e=>update('retention_days',Number(e.target.value))}/></label><label>Lưu thuộc tính span (ngày)<input type="number" required min="0" max={Math.min(14,form.retention_days)} value={form.payload_days} onChange={e=>update('payload_days',Number(e.target.value))}/><small>0: xóa thuộc tính trong chu kỳ dọn tiếp theo.</small></label><label>Lý do thay đổi<input required maxLength="500" value={form.reason} onChange={e=>update('reason',e.target.value)}/></label><button disabled={mutation.busy}>Lưu cấu hình logs</button></form><p className={s.note}>Dọn dữ liệu hết hạn chạy cùng worker. Có thể áp dụng ngay theo cấu hình đã lưu; mỗi lần xóa tối đa 1.000 trace. Tắt logging vẫn giữ bằng chứng chi phí và kiểm soát AI.</p><button disabled={mutation.busy} onClick={expire}>Dọn logs đã hết hạn</button>{mutation.notice}<details><summary>Lịch sử cấu hình và dọn logs</summary>{history.length?<ol>{history.map((row,i)=><li key={i}>{time(row.created_at)} · {row.action} · {row.reason}<pre>{JSON.stringify(row.detail,null,2)}</pre></li>)}</ol>:<p>Chưa có thay đổi cấu hình.</p>}</details></details>;
}

export default function AiTraceExplorer({platform=false,tenantId='',initialTraceId=null}) {
  const base=platform?'/platform/ai-logs':'/workspace/ai-logs';
  const [days,setDays]=useState(7),[service,setService]=useState(''),[outcome,setOutcome]=useState(''),[model,setModel]=useState(''),[id,setId]=useState(''),[filters,setFilters]=useState({}),[cursors,setCursors]=useState([null]),[selected,setSelected]=useState(initialTraceId),returnFocus=useRef(null);
  const [range,setRange]=useState(()=>rangeFor(7));
  const scope=platform?'?tenant_id='+encodeURIComponent(tenantId):'';
  const query=new URLSearchParams({...range,...filters});if(platform)query.set('tenant_id',tenantId);if(cursors.at(-1))query.set('cursor',cursors.at(-1));
  const resource=useResource(base+'?'+query), data=resource.data;
  const heading=useRef(null);
  const [notice,setNotice]=useState('');
  function apply(e){e.preventDefault();setFilters({service,outcome,model,trace_id:id});setCursors([null]);setSelected(null);setRange(rangeFor(days));}
  function refresh(){setRange(rangeFor(days));resource.reload();}
  return <div className={s.explorer}><header className={s.heading}><div><h2 ref={heading} tabIndex={-1}>Traces & logs</h2><p>Theo dõi từng bước xử lý, độ trễ và bằng chứng chi phí.</p></div><button onClick={refresh} disabled={resource.loading}>Làm mới traces</button></header>
    <form className={s.filters} onSubmit={apply}><label>Khoảng thời gian<select value={days} onChange={e=>setDays(Number(e.target.value))}><option value={1}>24 giờ</option><option value={7}>7 ngày</option><option value={30}>30 ngày</option><option value={90}>90 ngày</option></select></label><label>Dịch vụ<select value={service} onChange={e=>setService(e.target.value)}><option value="">Mọi dịch vụ</option><option value="worker">Worker</option><option value="main-api">Main API</option><option value="sale-ai">Sale AI</option></select></label><label>Kết quả<select value={outcome} onChange={e=>setOutcome(e.target.value)}><option value="">Mọi kết quả</option>{['COMPLETED','ERROR','MANUAL','REJECTED','RUNNING','INCOMPLETE'].map(v=><option key={v}>{v}</option>)}</select></label><label>Model<input placeholder="Mọi model" value={model} onChange={e=>setModel(e.target.value)} maxLength={200}/></label><label>Trace ID<input value={id} onChange={e=>setId(e.target.value)} placeholder="Tìm chính xác" maxLength={64}/></label><button>Lọc traces</button></form><ResourceState resource={resource}/>{data&&<>
    <dl className={s.health}>{[['Lượt được ghi',data.overview.counts.runs],['Lỗi',data.overview.counts.errors],['Chuyển thủ công',data.overview.counts.manual],['Độ trễ p95 (ms)',data.overview.counts.p95_ms],['Gọi có trace',data.overview.attempts.attempts]].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{number(value)}</dd></div>)}</dl>
    <p className={s.note}>Tokens được ghi: {number(data.overview.attempts.input_tokens)} vào / {number(data.overview.attempts.output_tokens)} ra · {number(data.overview.attempts.token_coverage)} / {number(data.overview.attempts.attempts)} lần gọi có số liệu tokens.</p><p className={s.note}>Cập nhật {time(data.freshness)} · {data.settings.collection_enabled?'Đang thu thập':'Đã tắt thu thập'} · Best effort: số lượt được ghi có thể thấp hơn số lượt tính phí. Hàng chờ tiến trình: {number(data.collection.pending)}; lỗi ghi: {number(data.collection.failed)}; bỏ qua: {number(data.collection.dropped)}.</p>
    <div className={s.scroll}><table><thead><tr><th>Luồng xử lý / thời gian</th><th>Dịch vụ</th><th>Kết quả</th><th>Thời gian</th><th>Spans / provider</th><th>Chi tiết</th></tr></thead><tbody>{data.items.map(trace=><tr key={trace.id} className={selected===trace.id?s.selected:''}><td><strong>{trace.operation}</strong><small>{time(trace.started_at)}</small><code>{trace.id}</code></td><td>{trace.service}</td><td><span className={trace.outcome==='ERROR'?s.errorBadge:s.badge}>{trace.outcome}</span></td><td>{number(trace.duration_ms)} ms</td><td>{trace.span_count} / {trace.provider_attempts}</td><td><button aria-label={'Xem trace '+trace.id} aria-expanded={selected===trace.id} onClick={e=>{returnFocus.current=e.currentTarget;setSelected(trace.id);}}>Xem trace</button></td></tr>)}</tbody></table></div>{!data.items.length&&<div className={s.empty}><h3>Chưa có trace phù hợp</h3><p>Thử bỏ bộ lọc, kiểm tra cấu hình thu thập hoặc chờ một lượt AI mới.</p></div>}
    <div className={s.pagination}><button disabled={resource.loading||cursors.length===1} onClick={()=>{setCursors(c=>c.slice(0,-1));setSelected(null);}}>Trang trước</button><span>Trang {cursors.length}</span><button disabled={resource.loading||!data.next_cursor} onClick={()=>{setCursors(c=>[...c,data.next_cursor]);setSelected(null);}}>Trang sau</button></div>
    {selected&&<TraceDetail key={selected} base={base} scope={scope} id={selected} close={()=>{setSelected(null);(returnFocus.current?.isConnected?returnFocus.current:heading.current)?.focus();}}/>}
    {notice&&<p role="status">{notice}</p>}<LogSettings key={data.settings.version} base={base} scope={scope} policy={data.settings} history={data.history} reload={resource.reload} onNotice={setNotice}/>
  </>}</div>;
}
function rangeFor(days){const end=new Date();return {from_time:new Date(end.getTime()-days*86400000).toISOString(),to_time:end.toISOString()};}
