"use client";
import { useEffect, useState, useRef } from "react";
import { api } from "../lib/api";
import { trackAiEvent } from "../lib/ai-operations";
import styles from "./AiOperations.module.css";

export default function AiFeedback({ conversationId, traceId, publicationId }) {
  const target = `${conversationId}:${traceId || publicationId}`;
  const activeTarget = useRef(target); activeTarget.current = target;
  const lock = useRef(false);
  const [vote, setVote] = useState(null);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    lock.current=false;setPending(false);setVote(null); setReason(""); setError("");
    if (traceId && conversationId) trackAiEvent("ai_result_rendered", { conversation_id: conversationId, trace_id: traceId });
  }, [traceId, publicationId, conversationId]);
  if (!conversationId || (!traceId && !publicationId)) return null;
  async function submit(helpful) {
    if (lock.current) return;
    lock.current=true;const selectedTarget=target;
    setPending(true); setError("");
    try {
      await api("/ai/output-feedback", "POST", { conversation_id: conversationId, target_type: traceId ? "TRACE" : "PUBLICATION",
        target_id: traceId || publicationId, helpful, reason: helpful ? "" : reason }, undefined, traceId ? "SALE" : "CUSTOMER");
      if(activeTarget.current===selectedTarget)setVote(helpful);
    } catch (err) { if(activeTarget.current===selectedTarget)setError(err.message); }
    finally { if(activeTarget.current===selectedTarget){lock.current=false;setPending(false);} }
  }
  return <div className={styles.feedback}>
    <span>{publicationId ? "Đề xuất này có hữu ích?" : "Kết quả AI này có hữu ích?"}</span>
    <button type="button" disabled={pending} aria-pressed={vote === true} onClick={() => submit(true)}>Hữu ích</button>
    <button type="button" disabled={pending} aria-pressed={vote === false} onClick={() => submit(false)}>Chưa hữu ích</button>
    <label>Lý do <select value={reason} onChange={e => setReason(e.target.value)}>
      <option value="">Chọn lý do (tùy chọn)</option><option value="incorrect_criteria">Hiểu sai nhu cầu</option>
      <option value="irrelevant_results">Kết quả chưa phù hợp</option><option value="missing_property">Thiếu căn hộ</option>
      <option value="unclear_explanation">Giải thích chưa rõ</option><option value="slow_response">Phản hồi chậm</option><option value="other">Khác</option>
    </select></label>
    {vote !== null && <small role="status">Đã ghi nhận phản hồi. Bạn có thể đổi đánh giá.</small>}
    {error && <span role="alert">{error}</span>}
  </div>;
}
