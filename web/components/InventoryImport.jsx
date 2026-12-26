"use client";
import { useEffect,useRef,useState } from 'react';
import { api,formatBillion } from '../lib/api';
import './consultation-workflow.css';

const example='[{"source_listing_id":"TIN-001","title":"Tên nhà từ nguồn","district":"Khu vực","price":2800000000,"area":70,"bedrooms":2,"availability":"UNKNOWN"}]';
const progressLabels={FAILED:'Nhập kho chưa hoàn tất. Kiểm tra lại tệp và tạo lần nhập mới.',CANCELLED:'Lần nhập đã hủy. Kiểm tra lại tệp trước khi tạo lần nhập mới.',UNKNOWN:'Chưa xác định được kết quả thực thi. Kiểm tra tiến trình hoặc liên hệ quản trị; chưa tạo lần nhập trùng.',RUNNING:'Đang nhập kho',QUEUED:'Đã xếp hàng nhập kho. Bạn có thể quay lại trang này để kiểm tra.'};
function csvRows(text){
  const rows=[];let row=[],value='',quoted=false;
  for(let i=0;i<text.length;i++){const c=text[i];if(c==='"'){if(quoted && text[i+1]==='"'){value+='"';i++;}else quoted=!quoted;}else if(!quoted && (c===',' || c==='\n')){row.push(value);value='';if(c==='\n'){rows.push(row);row=[];}}else if(c!=='\r')value+=c;}
  if(quoted)throw new Error('Tệp CSV có dấu ngoặc kép chưa đóng.');row.push(value);if(row.some(x=>x.trim()))rows.push(row);
  const names=rows.shift()?.map(x=>x.replace(/^\uFEFF/,'').trim());if(!names?.length || new Set(names).size!==names.length)throw new Error('Cần tên cột CSV riêng biệt.');
  return rows.filter(row=>row.some(x=>x.trim())).map((row,index)=>{if(row.length!==names.length)throw new Error(`Dòng ${index+2}: số cột không khớp tiêu đề.`);return Object.fromEntries(names.map((name,i)=>{const value=row[i].trim();if(['price','area','bedrooms','floor','storeys','latitude','longitude'].includes(name))return[name,value===''?null:Number(value)];if(['published','archived'].includes(name)){if(!['true','false',''].includes(value))throw new Error(`Dòng ${index+2}: ${name} dùng true hoặc false.`);return[name,value==='true'];}if(['amenities','media','verified_info','unverified_info'].includes(name))return[name,value?JSON.parse(value):[]];return[name,value || null];}));});
}
export default function InventoryImport({onImported}){
  const [source,setSource]=useState(''),[rights,setRights]=useState(''),[text,setText]=useState('');
  const [review,setReview]=useState(null),[accepted,setAccepted]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [batch,setBatch]=useState(null);
  const lock=useRef(false),keys=useRef(new Map()),errorRef=useRef(null);
  useEffect(()=>{if(error)errorRef.current?.focus();},[error]);
  useEffect(()=>{const id=new URLSearchParams(location.search).get('import');if(id)api('/staff/inventory-import/'+encodeURIComponent(id)).then(setBatch).catch(err=>setError(err.message));},[]);
  const remember=id=>{const url=new URL(location.href);url.searchParams.set('import',id);history.replaceState(history.state,'',url);};
  const check=async id=>{const result=await api('/staff/inventory-import/'+encodeURIComponent(id));setBatch(result);if(result.state==='COMMITTED'){setNotice(`Đã nhập ${result.result.creates} căn mới và cập nhật ${result.result.updates} căn. Các căn nhập vào chưa được công bố; kiểm tra nguồn trước khi tư vấn.`);onImported?.();}};
  const reset=()=>{setReview(null);setAccepted(false);setNotice('');};
  const run=async task=>{if(lock.current)return;lock.current=true;setBusy(true);setError('');try{await task();}catch(err){setError(err.message || 'Chưa thể nhập dữ liệu. Toàn bộ nội dung được giữ nguyên để bạn chỉnh sửa và thử lại.');}finally{lock.current=false;setBusy(false);}};
  const body=()=>({source_name:source.trim(),rights_declaration:rights.trim(),rows:JSON.parse(text)});
  return <details className="consultation-workflow"><summary>Nhập và kiểm tra tệp kho nhà</summary>
    <p>Hệ thống kiểm tra tối đa 25 dòng mỗi lượt. Mã tin và tên nguồn xác định căn cần cập nhật; các căn không có trong tệp vẫn được giữ nguyên. Các căn nhập vào được chuyển sang chưa công bố để kiểm tra nguồn trước khi tư vấn.</p>
    {error && <p role="alert" tabIndex={-1} ref={errorRef}>{error}</p>}{notice && <p role="status">{notice}</p>}
    {batch && <section aria-label="Tiến trình nhập kho"><h4>Tiến trình nhập kho</h4><p role="status">{batch.state==='COMMITTED'?'Đã hoàn tất nhập kho':progressLabels[batch.job?.state] || 'Tệp đã lưu để kiểm tra; chưa nhập vào kho.'}</p>
      {batch.job?.error_code && <p>Chi tiết: {batch.job.error_code}. Kho có thể đã thay đổi; kiểm tra lại tệp trước khi thử lần mới.</p>}
      <button type="button" className="staff-btn staff-btn-secondary" disabled={busy} onClick={()=>run(()=>check(batch.batch_id))}>Kiểm tra tiến trình nhập</button>
      {batch.row_results?.map(row=><p key={row.row}>Dòng {row.row}: đã {row.action==='NEW'?'thêm mới':'cập nhật'} · {row.property_id}</p>)}
    </section>}
    <form onSubmit={e=>{e.preventDefault();run(async()=>{const payload=body(),identity='preview:'+JSON.stringify(payload);if(!keys.current.has(identity))keys.current.set(identity,crypto.randomUUID());const result=await api('/staff/inventory-import/preview','POST',payload,null,null,{headers:{'Idempotency-Key':keys.current.get(identity)}});keys.current.delete(identity);setReview(result);setAccepted(false);});}}>
      <fieldset disabled={busy}><legend>Tệp nguồn và quyền sử dụng</legend>
        <label>Tên nguồn ổn định<input className="staff-input" required maxLength={100} value={source} onChange={e=>{setSource(e.target.value);reset();}} /></label>
        <label>Căn cứ được phép sử dụng dữ liệu<textarea className="staff-textarea" aria-label="Căn cứ được phép sử dụng dữ liệu" required minLength={20} maxLength={1000} value={rights} onChange={e=>{setRights(e.target.value);reset();}} /></label>
        <label>Chọn tệp CSV hoặc JSON<input className="staff-input" type="file" accept=".csv,.json" onChange={e=>{const file=e.target.files?.[0];if(!file)return;run(async()=>{if(file.size>60000)throw new Error('Tệp lớn hơn 60 KB. Chia thành các tệp nhỏ để kiểm tra.');const raw=await file.text();const rows=file.name.toLowerCase().endsWith('.csv')?csvRows(raw):JSON.parse(raw);if(!Array.isArray(rows))throw new Error('Tệp JSON cần chứa một danh sách dòng.');setText(JSON.stringify(rows,null,2));reset();});}} /></label>
        <details><summary>Tên cột và định dạng cần dùng</summary><p>Cần source_listing_id, price (VNĐ), area (m²). Các cột khác theo biểu mẫu nhà: title, district, bedrooms, property_type, availability (UNKNOWN, AVAILABLE, HELD, SOLD). Giá dùng số nguyên, không dùng “tỷ” hoặc dấu phân cách hàng nghìn. Tiện ích dùng danh sách JSON.</p><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{example}</pre></details>
        <label>Dữ liệu JSON để kiểm tra hoặc sửa<textarea className="staff-textarea" aria-label="Dữ liệu JSON để kiểm tra hoặc sửa" required rows={7} maxLength={60000} value={text} onChange={e=>{setText(e.target.value);reset();}} /></label>
        <button className="staff-btn staff-btn-secondary">Kiểm tra tệp trước khi nhập</button>
      </fieldset>
    </form>
    {review && <section><h4>Kết quả kiểm tra tệp</h4><p>{review.creates} căn mới · {review.updates} căn cập nhật · Không xóa căn do thiếu dòng.</p>
      {review.errors.map(item=><p key={item.row} role="alert">Dòng {item.row}: {item.message || item.fields.map(field=>`${field.field}: ${field.reason}`).join('; ')}. Sửa dữ liệu rồi kiểm tra lại.</p>)}
      {review.rows.map(item=><p key={item.row}>Dòng {item.row} · {item.action==='NEW'?'Thêm mới':'Cập nhật'} · {item.property.source_listing_id} · {item.property.title || 'Chưa có tiêu đề'} · {formatBillion(item.property.price)} · phiên bản {item.property.version}</p>)}
      <label className="consultation-check"><input type="checkbox" checked={accepted} disabled={busy || review.errors.length>0} onChange={e=>setAccepted(e.target.checked)} />Tôi đã kiểm tra nguồn, ánh xạ và các thay đổi trong tệp này</label>
      <button className="staff-btn staff-btn-primary" disabled={busy || !accepted || review.errors.length>0} onClick={()=>run(async()=>{const payload={...body(),batch_id:review.batch_id,inventory_version:review.inventory_version,reviewed:true};const identity=JSON.stringify(payload);if(!keys.current.has(identity))keys.current.set(identity,crypto.randomUUID());const result=await api('/staff/inventory-import/commit','POST',{...payload,idempotency_key:keys.current.get(identity)});setReview(null);setAccepted(false);if(result.batch_id){setBatch(result);remember(result.batch_id);setNotice('Đã gửi lần nhập vào hàng đợi. Kiểm tra tiến trình để biết khi nào kho cập nhật.');}else{setNotice(`Đã nhập ${result.creates} căn mới và cập nhật ${result.updates} căn.`);onImported?.();}})}>Nhập những thay đổi đã kiểm tra</button>
    </section>}
  </details>;
}
