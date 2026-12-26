"use client";
import { useEffect, useRef, useState } from "react";
import { api, labels } from "../../lib/api";
import Recommendation from "../../components/Recommendation";
import CustomSelect from "../../components/CustomSelect";
import Link from "next/link";
import CriteriaSummary from "../../components/CriteriaSummary";

export default function Result() {
  const [token, setToken] = useState("");
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [kind, setKind] = useState("QUESTION");
  const [unit, setUnit] = useState("");
  const [message, setMessage] = useState("");
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [loading, setLoading] = useState(true);
  const [errorStatus, setErrorStatus] = useState(null);
  const [feedbackError, setFeedbackError] = useState("");
  const [agency,setAgency] = useState('');
  const [consent,setConsent] = useState(false);
  const submitLock=useRef(false);
  const feedbackKeys=useRef(new Map());
  const feedbackErrorRef=useRef(null);
  useEffect(()=>{if(feedbackError)feedbackErrorRef.current?.focus();},[feedbackError]);

  async function load(value, selectedAgency=agency) {
    setLoading(true);
    setError("");
    setSent(false);
    setFeedbackError("");
    try {
      setData(await api("/result", "GET", undefined, value,undefined,{agencySlug:selectedAgency}));
      setError("");
      setErrorStatus(null);
    } catch (e) {
      if([401,403,404].includes(e.status))setData(null);
      setError(e.message);
      setErrorStatus(e.status || null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const selectedAgency=new URLSearchParams(window.location.search).get('agency') || '';
    if(selectedAgency && !/^[a-z0-9][a-z0-9-]{0,63}$/.test(selectedAgency)){setError('Liên kết không khả dụng.');setLoading(false);return;}
    setAgency(selectedAgency);
    const storageKey='hm_result'+(selectedAgency?`:${selectedAgency}`:'');
    let saved='';try{saved=sessionStorage.getItem(storageKey) || '';}catch{}
    const value = new URLSearchParams(window.location.hash.slice(1)).get('token') || saved;
    if(value)try{sessionStorage.setItem(storageKey,value);}catch{}
    window.history.replaceState(null, "", "/result"+(selectedAgency?`?agency=${encodeURIComponent(selectedAgency)}`:''));
    setToken(value);
    if (value) load(value,selectedAgency);
    else {
      setError("Cần liên kết riêng do chuyên viên cung cấp.");
      setLoading(false);
    }
  }, []);

  return (
    <main className="result result-page-container">
      <div className="result-card">
        <h1 className="result-title">{loading ? "Đang tải bản tư vấn" : data?.outdated_reason ? 'Bản tư vấn cần kiểm tra lại' : data ? data.items?.length ? "Kết quả tư vấn đã được kiểm tra" : "Chưa có căn hộ phù hợp với nhu cầu" : !token ? "Mở bản tư vấn bằng liên kết riêng" : errorStatus === 404 || errorStatus === 403 || errorStatus === 401 ? "Liên kết tư vấn không còn khả dụng" : "Chưa tải được bản tư vấn"}</h1>
        <p className="result-subtitle">
          Bản đề xuất được tổng hợp riêng theo nhu cầu của bạn. Vui lòng bảo mật liên kết này.
        </p>
        {data?.outdated_reason && <p role="alert" className="result-outdated">{data.outdated_reason} Đây là thông tin từ lần tư vấn trước. Chuyên viên sẽ cập nhật và gửi lại danh sách mới nhất cho bạn.</p>}
        {data && (data.outdated_reason || !data.items.length) && <a className="btn btn-outline no-print" href="#result-feedback">Hỏi chuyên viên hoặc yêu cầu gọi lại</a>}
        {error && (
          <p role="alert" style={{ background: "#fee2e2", color: "#991b1b", padding: "0.75rem 1rem", borderRadius: "8px", marginTop: "1rem", fontWeight: 600 }}>
            {error}
          </p>
        )}
        {loading && <p role="status">Đang kiểm tra quyền truy cập và tải dữ liệu tư vấn...</p>}
        {!loading && !data && <div className="buyer-criteria-actions no-print">
          <Link href={agency?`/agencies/${encodeURIComponent(agency)}/chat`:'/chat'} className="btn btn-primary">Trở lại cuộc tư vấn</Link>
          {token && <button type="button" onClick={() => load(token)} className="btn btn-outline">Thử tải lại</button>}
        </div>}
      </div>

      {data && (
        <>
          {data.message && (
            <div style={{ background: "var(--primary-light)", padding: "1rem 1.25rem", borderRadius: "6px", marginBottom: "1.75rem" }}>
              <p className="notice" style={{ color: "var(--primary)", fontWeight: 600 }}>
                {data.message}
              </p>
            </div>
          )}

          <div className="result-criteria-card">
            <h2>Nhu cầu đã xác nhận</h2>
            <CriteriaSummary profile={data.criteria} />
            {data.reviewed_at && <p>Đã duyệt bởi {data.reviewer_name || 'chuyên viên phụ trách'} · {new Date(data.reviewed_at).toLocaleString('vi-VN')} · Nhu cầu phiên bản {data.requirement_version}</p>}
            {data.introduction && <p>{data.introduction}</p>}
          </div>

          <div style={{ marginBottom: "2rem" }}>
            <h2 style={{ fontSize: "1.4rem", fontWeight: 800, color: "var(--primary)", marginBottom: "1rem" }}>
              Căn hộ đề xuất tuyển chọn ({data.items?.length || 0})
            </h2>
            {data.items.map(i => (
              <Recommendation key={i.unit_id} item={i} current={!data.outdated_reason} />
            ))}
            {data.items.length === 0 && <p>{data.outdated_reason?'Bản duyệt trước đây chưa có căn phù hợp; kho nhà đã thay đổi và chuyên viên sẽ cập nhật lại.':'Chưa có căn hộ nào phù hợp đầy đủ các tiêu chí đã chọn. Chuyên viên sẽ liên hệ để cùng bạn cân nhắc thêm các lựa chọn khác.'}</p>}
          </div>

          {data.blockers && data.blockers.length > 0 && (
            <div style={{ background: "#fdfbf7", border: "1px solid rgba(181, 138, 70, 0.3)", borderRadius: "8px", padding: "1rem", marginBottom: "2rem" }}>
              {data.blockers.map(x => (
                <p key={x.criterion} style={{ fontSize: "0.85rem", color: "var(--secondary-hover)" }}>
                  Nếu thay đổi riêng <strong>{labels[x.criterion] || x.criterion}</strong>: có {x.count_if_removed} căn có thể đạt điều kiện còn lại. Chuyên viên sẽ trao đổi lại trước khi sửa nhu cầu.
                </p>
              ))}
            </div>
          )}

          <div className="bar result-action-bar no-print">
            <button onClick={() => window.print()} className="btn btn-outline">
              <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: "18px" }}>print</span>
              <span>In bản tư vấn</span>
            </button>
            <button onClick={() => load(token)} className="btn btn-secondary">
              <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: "18px" }}>refresh</span>
              <span>Kiểm tra cập nhật</span>
            </button>
          </div>

          <form
            className="result-feedback-form no-print"
            id="result-feedback"
            onSubmit={async e => {
              e.preventDefault();
              if(submitLock.current)return;
              submitLock.current=true;
              setBusy(true);
              setFeedbackError("");
              setSent(false);
              try {
                const body={kind,unit_id:unit || null,message,phone:kind==='CALLBACK'?phone:null,consent:kind==='CALLBACK'?consent:null};
                const identity=JSON.stringify(body);
                if(!feedbackKeys.current.has(identity))feedbackKeys.current.set(identity,crypto.randomUUID());
                await api(
                  "/feedback",
                  "POST",
                  {...body,idempotency_key:feedbackKeys.current.get(identity)},
                  token,undefined,{agencySlug:agency}
                );
                setSent(true);
                setMessage("");
                setPhone("");
                setConsent(false);
              } catch (err) {
                setFeedbackError(err.message);
                if ([401, 403, 404].includes(err.status)) {
                  setData(null);
                  setError(err.message);
                  setErrorStatus(err.status);
                }
              } finally {
                submitLock.current=false;
                setBusy(false);
              }
            }}
          >
            <h2 style={{ fontSize: "1.25rem", fontWeight: 700, color: "var(--primary)" }}>
              Trao đổi tiếp với chuyên viên
            </h2>

            <div>
              <label style={{ display: "block", marginBottom: "0.4rem" }}>Loại phản hồi</label>
              <CustomSelect
                value={kind}
                onChange={val => {
                  setKind(val);
                  setPhone("");
                  setConsent(false);
                }}
                options={[
                  { value: "QUESTION", label: "Đặt câu hỏi / sửa nhu cầu", subtitle: "Nhận giải đáp từ chuyên viên" },
                  { value: "INTEREST", label: "Quan tâm căn hộ", subtitle: "Nhận bảng giá và tài liệu chi tiết" },
                  { value: "CALLBACK", label: "Tôi muốn chuyên viên gọi lại", subtitle: "Tư vấn trực tiếp qua điện thoại" },
                ]}
                variant="form"
                ariaLabel="Loại phản hồi"
              />
            </div>

            <div>
              <label style={{ display: "block", marginBottom: "0.4rem" }}>Căn hộ</label>
              <CustomSelect
                value={unit}
                onChange={setUnit}
                options={[
                  { value: "", label: "Không chọn cụ thể" },
                  ...data.items.map(i => ({
                    value: i.unit_id,
                    label: `Căn ${i.unit_id}`,
                    subtitle: `${i.bedrooms} PN · ${i.area} m²`
                  }))
                ]}
                variant="form"
                ariaLabel="Căn hộ"
              />
            </div>

            <label>
              Nội dung
              <textarea
                maxLength={2000}
                required={kind === "QUESTION"}
                value={message}
                onChange={e => setMessage(e.target.value)}
                rows={4}
              />
            </label>

            {kind === "CALLBACK" && (
              <label>
                Số điện thoại nhận tư vấn
                <input
                  type="tel"
                  required
                  value={phone}
                  onChange={e => setPhone(e.target.value)}
                  pattern="[+0-9 ()-]{8,20}"
                  placeholder="Ví dụ: 0912 345 678"
                />
              </label>
            )}
            {kind==='CALLBACK' && <label className="result-contact-consent"><input type="checkbox" required checked={consent} onChange={e=>setConsent(e.target.checked)} />Tôi đồng ý nhận cuộc gọi tư vấn từ chuyên viên phụ trách.</label>}

            {data.outdated_reason && kind==='INTEREST' && <p role="status">Bản tư vấn đã cũ. Chọn hỏi thêm hoặc yêu cầu gọi lại để chuyên viên kiểm tra.</p>}
            <button type="submit" disabled={busy || loading || (kind==='INTEREST' && !!data.outdated_reason) || (kind==='CALLBACK' && !consent)} className="btn btn-primary" style={{ alignSelf: "flex-start", padding: "0.75rem 1.5rem" }}>
              {busy ? "Đang gửi..." : "Gửi phản hồi"}
            </button>

            {feedbackError && <p role="alert" ref={feedbackErrorRef} tabIndex={-1}>{feedbackError} Nội dung phản hồi được giữ lại để bạn thử gửi lại.</p>}

            {sent && (
              <p role="status" style={{ background: "var(--primary-light)", color: "var(--primary)", padding: "0.75rem 1rem", borderRadius: "8px", fontWeight: 600 }}>
                Đã gửi tới chuyên viên phụ trách. Chuyên viên sẽ liên hệ lại theo số điện thoại hoặc phản hồi trực tiếp trong cuộc tư vấn.
              </p>
            )}
          </form>
        </>
      )}
    </main>
  );
}
