"use client";
import { useEffect, useRef, useState } from "react";
import Link from './BuyerLink';
import { api, formatBillion } from "../lib/api";

const HISTORY_LIMIT = 20;
const STARTERS = [
  "Tìm căn hộ 2 phòng ngủ dưới 3 tỷ",
  "Có căn nào ở Tây Hồ khoảng 5 tỷ không?",
  "Nhà 3pn tầm 4 tỷ 5, ưu tiên gần trường học",
];
const STATUS = {
  available: { text: "Còn mở bán", color: "#10b981" },
  reserved: { text: "Đang giữ chỗ", color: "#d97706" },
  sold: { text: "Đã bán", color: "#dc2626" },
};

function UnitCard({ unit }) {
  const status = STATUS[unit.status] || null;
  const name = unit.project || unit.title || "Căn hộ";
  const specs = [
    unit.bedrooms != null ? `${unit.bedrooms} PN` : null,
    unit.area_m2 ? `${Number(unit.area_m2).toFixed(1)} m²` : null,
    unit.floor != null ? `Tầng ${unit.floor}` : null,
    unit.direction ? `Hướng ${unit.direction}` : null,
  ].filter(Boolean).join(" · ");
  return (
    <div style={{ border: "1px solid var(--border-subtle)", borderRadius: "10px", padding: "0.7rem 0.85rem", background: "#fff" }}>
      <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", alignItems: "flex-start" }}>
        <div style={{ minWidth: 0 }}>
          <strong style={{ fontSize: "0.88rem", color: "var(--primary)", display: "block", overflowWrap: "anywhere" }}>{name}</strong>
          <span style={{ fontSize: "0.75rem", color: "var(--tertiary)" }}>Mã {unit.id}{unit.district ? ` · ${unit.district}` : ""}</span>
        </div>
        <strong style={{ fontSize: "0.9rem", whiteSpace: "nowrap" }}>{formatBillion(unit.price)}</strong>
      </div>
      {specs && <div style={{ fontSize: "0.8rem", marginTop: "0.3rem" }}>{specs}</div>}
      {unit.highlights?.length > 0 && (
        <ul style={{ margin: "0.4rem 0 0", paddingLeft: "1.1rem", fontSize: "0.78rem", lineHeight: 1.45 }}>
          {unit.highlights.slice(0, 3).map((point) => <li key={point}>{point}</li>)}
        </ul>
      )}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "0.45rem" }}>
        {status ? <span style={{ fontSize: "0.72rem", fontWeight: 600, color: status.color }}>● {status.text}</span> : <span />}
        <Link href={`/homes/${unit.id}`} target="_blank" rel="noopener noreferrer" style={{ fontSize: "0.78rem", fontWeight: 600, textDecoration: "underline" }}>
          Xem chi tiết
        </Link>
      </div>
    </div>
  );
}

export function AssistantBubble({ msg }) {
  const units = [...(msg.referenced_units || []), ...(msg.units || [])];
  return (
    <div className="buyer-message-row buyer-assistant-row">
      <div className="consultant-avatar" style={{ width: "34px", height: "34px", flexShrink: 0, marginTop: "2px" }}>
        <span aria-hidden="true" className="material-symbols-outlined" style={{ fontSize: "18px" }}>smart_toy</span>
      </div>
      <div className="message-bubble msg-sale-modern buyer-message-bubble">
        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", marginBottom: "0.25rem" }}>
          <strong style={{ fontSize: "0.82rem", color: "var(--primary)" }}>Trợ lý AI</strong>
          {msg.relaxed_label && (
            <span style={{ fontSize: "0.68rem", background: "#fff7e6", color: "#b45309", padding: "0.1rem 0.45rem", borderRadius: "9999px", fontWeight: 600 }}>
              Gợi ý thay thế
            </span>
          )}
        </div>
        <div className="buyer-message-text" style={{ fontSize: "0.92rem", lineHeight: 1.55, whiteSpace: "pre-line" }}>{msg.text}</div>
        {units.length > 0 && (
          <div style={{ display: "grid", gap: "0.5rem", marginTop: "0.6rem" }}>
            {units.map((unit) => <UnitCard key={unit.id} unit={unit} />)}
          </div>
        )}
      </div>
    </div>
  );
}

export default function CustomerAssistant({ onHandoff, conversationId, onBusyChange }) {
  const [history, setHistory] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef(null);
  const turnRef = useRef(null);

  useEffect(() => {
    let active=true;
    api(`/conversations/${conversationId}/messages`, 'GET', undefined, undefined, 'customer').then(res=>{
      if(active)setHistory((res.messages||[]).filter(m=>['CUSTOMER','ASSISTANT'].includes(m.sender_role)&&m.kind==='TEXT').map(m=>({role:m.sender_role==='CUSTOMER'?'customer':'assistant',text:m.text,...m.payload})));
    }).catch(()=>{});
    return ()=>{active=false;};
  }, [conversationId]);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [history, loading]);

  async function send(text) {
    const content = text.trim();
    if (!content || loading) return;
    if(!turnRef.current||turnRef.current.text!==content)turnRef.current={id:crypto.randomUUID(),text:content};
    const next = [...history, { role: "customer", text: content }];
    setHistory(next);
    setInput("");
    setError("");
    setLoading(true);
    onBusyChange?.(true);
    try {
      const payload = next.slice(-HISTORY_LIMIT).map((m) => ({ role: m.role, text: m.text.slice(0, 2000) }));
      let res = await api("/customer/assistant", "POST", { messages: payload, client_message_id:turnRef.current.id }, undefined, "customer");
      for(let attempt=0;res.id&&!res.reply&&['RESERVED','UNKNOWN'].includes(res.state)&&attempt<45;attempt++){
        await new Promise(resolve=>setTimeout(resolve,2000));
        res=await api(`/customer/assistant/${res.id}`, 'GET', undefined, undefined, 'customer');
      }
      if(res.handoff_required){ await onHandoff(); return; }
      if(!res.reply)throw new Error('Trợ lý AI chưa thể phản hồi lúc này. Bạn có thể kết nối trực tiếp với chuyên viên tư vấn.');
      turnRef.current=null;
      setHistory((old) => [...old, {
        role: "assistant", text: res.reply, units: res.units || [], referenced_units: res.referenced_units || [],
        relaxed_label: res.relaxed_label || "", criteria: res.criteria || null,
      }]);
    } catch (err) {
      setInput(content);
      setError(err.message || "Hệ thống tạm thời chưa nhận được phản hồi từ trợ lý AI. Bạn vui lòng thử lại hoặc kết nối trực tiếp với chuyên viên tư vấn.");
    } finally {
      setLoading(false);
      onBusyChange?.(false);
    }
  }

  function handoff() { onHandoff(); }

  return (
    <>
      <div className="context-bar" style={{ fontSize: "0.78rem" }}>
        <span style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
          <span aria-hidden="true" className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>info</span>
          <span>Thông tin từ Trợ lý AI dựa trên dữ liệu hiện có tại HomeMatch và mang tính tham khảo. Mức giá chính thức, chính sách bán hàng và tình trạng giữ chỗ sẽ do chuyên viên trực tiếp xác nhận.</span>
        </span>
        {history.length > 0 && (
          <button type="button" onClick={handoff} className="btn btn-outline" style={{ fontSize: "0.75rem", padding: "0.3rem 0.65rem", whiteSpace: "nowrap" }}>
            Gửi cho chuyên viên
          </button>
        )}
      </div>

      <div className="chat-messages">
        {history.length === 0 && (
          <div style={{ textAlign: "center", padding: "2.5rem 1.5rem", color: "var(--tertiary)", fontSize: "0.9rem" }}>
            <span className="material-symbols-outlined text-secondary" style={{ fontSize: "36px", marginBottom: "0.5rem", display: "inline-block" }}>smart_toy</span>
            <p style={{ fontWeight: 600, color: "var(--primary)", marginBottom: "0.25rem" }}>Trợ lý AI của HomeMatch</p>
            <p style={{ maxWidth: "440px", margin: "0 auto 1rem", fontSize: "0.85rem" }}>
              Bạn hãy chia sẻ ngân sách dự kiến, số phòng ngủ và khu vực quan tâm. Trợ lý AI sẽ gợi ý các căn hộ phù hợp hoặc đề xuất phương án tối ưu tại khu vực lân cận.
            </p>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", justifyContent: "center" }}>
              {STARTERS.map((s) => (
                <button key={s} type="button" className="btn btn-outline" style={{ fontSize: "0.78rem", padding: "0.35rem 0.75rem" }} onClick={() => send(s)}>{s}</button>
              ))}
            </div>
          </div>
        )}

        {history.map((msg, index) => msg.role === "customer" ? (
          <div key={index} className="buyer-message-row buyer-customer-row">
            <div className="message-bubble msg-customer buyer-message-bubble"><div className="buyer-message-text">{msg.text}</div></div>
          </div>
        ) : <AssistantBubble key={index} msg={msg} />)}

        {loading && (
          <div className="message-bubble msg-system" role="status">Trợ lý AI đang tìm kiếm căn hộ phù hợp...</div>
        )}
        {error && <div className="message-bubble msg-system" role="alert" style={{ color: "#dc2626" }}>{error}</div>}
        <div ref={endRef} />
      </div>

      <form className="chat-composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
        <input
          type="text"
          placeholder="Hỏi trợ lý AI về căn hộ, nhà ở trên HomeMatch..."
          value={input}
          maxLength={2000}
          onChange={(e) => setInput(e.target.value)}
          disabled={loading}
        />
        <button type="submit" className="btn btn-primary" style={{ padding: "0.75rem 1.5rem", display: "inline-flex", alignItems: "center", gap: "0.4rem" }}
          disabled={loading || !input.trim()}>
          <span>{loading ? "Đang trả lời..." : "Hỏi AI"}</span>
          <span aria-hidden="true" className="material-symbols-outlined" style={{ fontSize: "16px" }}>send</span>
        </button>
      </form>
    </>
  );
}
