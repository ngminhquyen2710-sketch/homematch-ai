"use client";

import { useCallback, useEffect, useState, useRef } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { staffApi } from "../../../../../lib/staff";

export default function ConsultationHistoryPage() {
  const { id } = useParams();
  const activeId = useRef(id);activeId.current=id;
  const readLock = useRef(false);
  const [conversation, setConversation] = useState(null);
  const [messages, setMessages] = useState([]);
  const [nextBeforeSeq, setNextBeforeSeq] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState(null);

  const loadHistory = useCallback(async (beforeSeq) => {
    if(readLock.current)return;readLock.current=true;
    const selected=id;
    try {
      setError(null);
      const result = await staffApi.conversation(id, beforeSeq);
      if(activeId.current!==selected)return;
      setConversation(result.conversation || result);
      const pageMessages = (result.messages || []).slice().sort((a, b) => a.seq - b.seq);
      setMessages((current) => {
        if (!beforeSeq) return pageMessages;
        const seen = new Set(current.map((message) => message.id || message.seq));
        return [...pageMessages.filter((message) => !seen.has(message.id || message.seq)), ...current]
          .sort((a, b) => a.seq - b.seq);
      });
      setNextBeforeSeq(result.next_before_seq ?? null);
    } catch (err) {
      if(activeId.current!==selected)return;
      if([401,403].includes(err.status)){setConversation(null);setMessages([]);}
      setError(err.message || "Không thể tải lịch sử cuộc tư vấn.");
    } finally {
      if(activeId.current!==selected)return;
      readLock.current=false;setLoading(false);
      setLoadingOlder(false);
    }
  }, [id]);

  useEffect(() => {
    readLock.current=false;setLoading(true);setConversation(null);setMessages([]);setNextBeforeSeq(null);
    loadHistory();
  }, [loadHistory]);

  const loadOlder = () => {
    if (nextBeforeSeq === null || loadingOlder) return;
    setLoadingOlder(true);
    loadHistory(nextBeforeSeq);
  };

  const senderLabel = (message) => {
    if (message.sender_role === "CUSTOMER") return "Khách hàng";
    if (message.sender_role === "SYSTEM") return "Thông báo hệ thống";
    if (message.sender_role === "SALE") return message.sender_name || "Chuyên viên tư vấn";
    return message.sender_name || message.sender_role || "Người gửi";
  };

  return (
    <section className="staff-consultation-history">
      <div className="staff-page-header">
        <div>
          <h1 className="staff-page-title">Lịch sử tư vấn</h1>
          <p style={{ color: "var(--staff-text-muted)", fontSize: "14px", marginTop: "4px" }}>
            Mã cuộc tư vấn: <code>{id}</code>
            {conversation?.assigned_sale_name ? ` · Chuyên viên phụ trách: ${conversation.assigned_sale_name}` : ""}
          </p>
        </div>
        <Link href="/staff/consultations" className="staff-btn staff-btn-secondary">Quay lại danh sách tư vấn</Link>
      </div>

      {error && <div className="staff-alert staff-alert-error" role="alert">{error}</div>}

      <div className="staff-card">
        <div className="staff-card-header">
          <h2 className="staff-card-title">Biên bản cuộc trò chuyện (chỉ đọc)</h2>
          {conversation && <span className={`staff-badge ${conversation.status === "OPEN" ? "staff-badge-emerald" : "staff-badge-neutral"}`}>
            {conversation.status === "OPEN" ? "Đang mở" : "Đã đóng"}
          </span>}
        </div>

        {nextBeforeSeq !== null && (
          <div style={{ textAlign: "center", marginBottom: "16px" }}>
            <button type="button" className="staff-btn staff-btn-secondary" onClick={loadOlder} disabled={loadingOlder}>
              {loadingOlder ? "Đang tải…" : "Tải tin nhắn cũ hơn"}
            </button>
          </div>
        )}

        {loading ? (
          <p style={{ padding: "32px", textAlign: "center", color: "var(--staff-text-muted)" }}>Đang tải lịch sử…</p>
        ) : messages.length === 0 ? (
          <p style={{ padding: "32px", textAlign: "center", color: "var(--staff-text-muted)" }}>Chưa có tin nhắn nào trong cuộc tư vấn này.</p>
        ) : (
          <div className="staff-consultation-transcript">
            {messages.map((message) => {
              const isCustomer = message.sender_role === "CUSTOMER";
              const isSystem = message.sender_role === "SYSTEM";
              return (
                <article className={`staff-transcript-message ${isSystem ? "system" : isCustomer ? "customer" : "sale"}`} key={message.id || message.seq}>
                  <div className="staff-transcript-meta">
                    {senderLabel(message)} · {message.created_at ? new Date(message.created_at).toLocaleString("vi-VN") : `Tin nhắn #${message.seq}`}
                  </div>
                  <div className="staff-transcript-content">
                    {message.text ?? message.content ?? message.payload?.text ?? "Thông báo hệ thống"}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
