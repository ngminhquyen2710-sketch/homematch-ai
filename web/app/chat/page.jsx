"use client";
import { UnitImage } from "../../components/MediaImage";
import { useEffect, useState, useRef, useCallback, useMemo, Suspense } from "react";
import Link from '../../components/BuyerLink';
import { useSearchParams } from "next/navigation";
import { api, formatBillion } from "../../lib/api";
import { subscribeToEvents } from "../../lib/conversation";
import { useToast } from "../../components/Toast";
import CriteriaCard from "../../components/CriteriaCard";
import CriteriaSummary from '../../components/CriteriaSummary';
import AiFeedback from '../../components/AiFeedback';
import CustomerAssistant, { AssistantBubble } from '../../components/CustomerAssistant';
import { trackAiEvent } from '../../lib/ai-operations';
import { useRecommendationImpressions } from '../../lib/recommendation-telemetry';
import { buyerFlow, mergeBuyerMessages, effectiveRecommendationStatus, expireRecommendationMessages } from '../../lib/buyer-consultation';
import { createSessionOnce } from '../../lib/customer-session';

function formatTime(isoString) {
  if (!isoString) return "";
  try {
    return new Date(isoString).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function getPropertyDisplayName(unit) {
  if (unit?.title && unit.title !== unit.id && unit.title !== unit.project_name) return unit.title;
  return unit?.property_type === "HOUSE" ? "nhà riêng" : "căn hộ";
}

function getPropertyInterestMessage(unit) {
  const displayName = getPropertyDisplayName(unit);
  const project = unit.project_name ? ` thuộc dự án ${unit.project_name}` : "";
  const details = [
    unit.id ? `mã căn ${unit.id}` : null,
    unit.price != null ? `giá ${formatBillion(unit.price)}` : null,
    unit.bedrooms != null ? `${unit.bedrooms} phòng ngủ` : null,
    unit.area != null ? `${Number(unit.area).toFixed(1)} m²` : null,
  ].filter(Boolean).join(", ");

  return `Tôi đang quan tâm đến ${displayName}${project}${details ? ` (${details})` : ""}. Bạn tư vấn thêm giúp tôi nhé!`;
}

// Dung chung 1 request tao phien: React (dev) chay effect 2 lan -> 2 phien cung luc, cookie cua phien
// sau ghi de phien truoc nen hoi thoai dang mo bi 401. Loi thi xoa de lan sau tao lai.

// Tin nhan de xuat can ho — mac dinh THU GON thanh 1 the tom tat, bam vao moi xoe ra day du cac
// the can ho (va bam lai de thu gon). Moi tin nhan tu quan ly trang thai xoe/thu gon rieng.
import MatchAssessment from '../../components/MatchAssessment';

function RecommendationCard({ msg, displayName, interestedUnits, onInterest, conversationId, closed = false }) {
  const [expanded, setExpanded] = useState(false);
  const cardsRef = useRef(null);
  const status=effectiveRecommendationStatus(msg.payload);
  useRecommendationImpressions(cardsRef,expanded && status==='CURRENT',conversationId,msg.payload?.publication_id);
  const items = msg.payload?.items || [];
  const prices = items.map((it) => it.price).filter(Boolean);
  const priceRange = prices.length
    ? prices.length > 1 && Math.min(...prices) !== Math.max(...prices)
      ? `${formatBillion(Math.min(...prices), 1)} – ${formatBillion(Math.max(...prices), 1)}`
      : formatBillion(prices[0], 1)
    : null;

  return (
    <div ref={cardsRef} style={{ width: "100%", margin: "0.5rem 0" }}>
      <div style={{ display: "flex", gap: "0.65rem", alignItems: "flex-start", marginBottom: "0.75rem" }}>
        <div className="consultant-avatar" style={{ width: "34px", height: "34px", fontSize: "0.85rem", flexShrink: 0, marginTop: "2px" }}>
          {displayName.substring(0, 1).toUpperCase()}
        </div>
        <div className="message-bubble msg-sale-modern" style={{ flex: 1 }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", marginBottom: "0.25rem" }}>
            <strong style={{ fontSize: "0.82rem", color: "var(--primary)" }}>{displayName}</strong>
            <span style={{
              fontSize: "0.68rem",
              background: "var(--primary-light)",
              color: "var(--primary)",
              padding: "0.1rem 0.45rem",
              borderRadius: "9999px",
              fontWeight: 600
            }}>
              Chuyên viên HomeMatch
            </span>
          </div>
          <div style={{ wordBreak: "break-word", fontSize: "0.92rem", lineHeight: 1.55 }}>
            {msg.text}
          </div>
          {msg.payload?.reviewed_at && <p>Đã duyệt bởi {msg.payload.reviewer_name || 'chuyên viên phụ trách'} · {new Date(msg.payload.reviewed_at).toLocaleString('vi-VN')}</p>}
          {msg.payload?.criteria && <details><summary>Nhu cầu đã duyệt · Phiên bản {msg.payload.requirement_version}</summary><CriteriaSummary profile={msg.payload.criteria} /></details>}
          {status!=='CURRENT' && <p role="status" className="match-caution">{status==='EXPIRED'?'Dữ kiện nguồn đã hết thời hạn kiểm tra. Hãy hỏi chuyên viên để kiểm tra và duyệt lại.':'Đề xuất đã được thay thế hoặc thu hồi. Hãy xem bản cập nhật.'}</p>}
          {msg.created_at && (
            <div style={{ fontSize: "0.68rem", color: "var(--tertiary)", marginTop: "0.35rem", textAlign: "right" }}>
              {formatTime(msg.created_at)}
            </div>
          )}
        </div>
      </div>

      <button type="button" className="reco-toggle" onClick={() => setExpanded((v) => !v)} aria-expanded={expanded}>
        <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: "20px" }}>apartment</span>
        <span className="reco-toggle-text">
          {items.length} căn hộ được đề xuất
          {priceRange && <span className="reco-toggle-price"> · {priceRange}</span>}
        </span>
        <span className={`material-symbols-outlined reco-toggle-chevron ${expanded ? "open" : ""}`} aria-hidden="true" style={{ fontSize: "20px" }}>
          expand_more
        </span>
      </button>

      <div className={`reco-collapse ${expanded ? "open" : ""}`}>
        <div className="reco-collapse-inner">
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "1rem", paddingTop: "0.75rem" }}>
            {items.map(item => (
              <div
                key={item.unit_id}
                data-ai-unit={item.unit_id}
                style={{
                  background: "#fff",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "12px",
                  overflow: "hidden",
                  boxShadow: "var(--shadow-card)"
                }}
              >
                <div style={{ height: "140px", position: "relative" }}>
                  <UnitImage
                    unitId={item.unit_id} media={item.media}
                    alt={item.title || item.project_name || "Bất động sản được đề xuất"}
                    style={{ width: "100%", height: "100%", objectFit: "cover" }}
                  />
                  <span className="card-badge card-badge-gold" style={{ position: "absolute", top: "0.6rem", left: "0.6rem", fontSize: "0.7rem", padding: "0.2rem 0.5rem" }}>
                    Chuyên viên đã duyệt
                  </span>
                </div>
                <div style={{ padding: "1rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
                    <strong style={{ fontSize: "1.15rem", color: "var(--primary)" }}>{formatBillion(item.price)}</strong>
                    <span style={{ fontSize: "0.8rem", color: "var(--tertiary)" }}>{item.bedrooms}PN · {Number(item.area).toFixed(1)} m²</span>
                  </div>
                  <h4 style={{ fontSize: "0.95rem", margin: "0.3rem 0" }}>
                    <Link href={`/homes/${item.unit_id}`} style={{ color: "var(--text-dark)" }} onClick={() => trackAiEvent('recommendation_clicked',{
                      conversation_id:conversationId,publication_id:msg.payload?.publication_id,unit_id:item.unit_id})}>
                      {item.title || item.project_name || "Bất động sản được đề xuất"}
                    </Link>
                  </h4>
                  <p style={{ fontSize: "0.8rem", color: "var(--tertiary)", marginBottom: "0.75rem" }}>
                    {item.project_name} · {item.district}
                  </p>

                  <MatchAssessment assessment={item.match_assessment} />
                  {/* Verified Evidence */}
                  {item.evidence?.matched && item.evidence.matched.length > 0 && (
                    <div style={{ background: "var(--primary-light)", padding: "0.5rem", borderRadius: "6px", fontSize: "0.78rem", marginBottom: "0.75rem" }}>
                      <strong style={{ color: "var(--primary)", display: "block" }}>Khớp tiêu chí:</strong>
                      {item.evidence.matched.map((m, i) => (
                        <span key={i} style={{ marginRight: "0.4rem" }}>✓ {m.criterion}</span>
                      ))}
                    </div>
                  )}

                  {interestedUnits.has(`${msg.payload?.publication_id}:${item.unit_id}`) ? (
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.5rem" }}>
                      <Link href={`/homes/${item.unit_id}`} className="btn btn-outline" style={{ fontSize: "0.8rem", padding: "0.35rem" }}>
                        Xem chi tiết
                      </Link>
                      <span style={{
                        display: "flex", alignItems: "center", justifyContent: "center",
                        fontSize: "0.8rem", padding: "0.35rem", borderRadius: "8px",
                        background: "var(--primary-light)", color: "var(--primary)", fontWeight: 600
                      }}>
                        ✓ Đã quan tâm
                      </span>
                    </div>
                  ) : (
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.5rem" }}>
                      <Link href={`/homes/${item.unit_id}`} className="btn btn-outline" style={{ fontSize: "0.8rem", padding: "0.35rem" }}>
                        Xem chi tiết
                      </Link>
                      <button
                        onClick={() => onInterest(msg.payload?.publication_id, item.unit_id)}
                        disabled={closed || status !== 'CURRENT'}
                        className="btn btn-primary"
                        style={{ fontSize: "0.8rem", padding: "0.35rem" }}
                      >
                        Quan tâm căn này
      </button>

      {status==='CURRENT' && <AiFeedback conversationId={conversationId} publicationId={msg.payload.publication_id} />}
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function ChatInner() {
  const searchParams = useSearchParams();
  const unitId = searchParams.get("unit_id");
  const { showToast } = useToast();

  const [convId, setConvId] = useState(null);
  const [conversation, setConversation] = useState(null);
  const isClosed = conversation?.status === 'CLOSED';
  const [startingChat, setStartingChat] = useState(false);
  const [newChatError, setNewChatError] = useState('');
  const startingChatRef = useRef(false);
  const [messages, setMessages] = useState([]);
  useEffect(()=>{
    const deadlines=messages.filter(message=>message.kind==='RECOMMENDATION' && message.payload?.status==='CURRENT')
      .map(message=>Date.parse(message.payload.source_fresh_until)).filter(Number.isFinite);
    if(!deadlines.length)return;
    const deadline=Math.min(...deadlines);
    let timer;
    const check=()=>{
      clearTimeout(timer);
      setMessages(previous=>expireRecommendationMessages(previous));
      const remaining=deadline-Date.now();
      if(remaining>0)timer=setTimeout(check,Math.min(remaining,60000));
    };
    check();window.addEventListener('focus',check);document.addEventListener('visibilitychange',check);
    return()=>{clearTimeout(timer);window.removeEventListener('focus',check);document.removeEventListener('visibilitychange',check);};
  },[messages]);
  const [inputText, setInputText] = useState("");
  const [unitContext, setUnitContext] = useState(null);
  const [sending, setSending] = useState(false);
  const [cooldownUntil, setCooldownUntil] = useState(0);
  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const [sessionAttempt, setSessionAttempt] = useState(0);
  const sessionReadyRef = useRef(false);
  useEffect(() => {
    const limited = (event) => setCooldownUntil((old) => Math.max(old, event.detail.until));
    const retry = () => { if (!sessionReadyRef.current) setSessionAttempt((old) => old + 1); };
    window.addEventListener("homematch:rate-limit", limited);
    window.addEventListener("homematch:retry-ready", retry);
    return () => {
      window.removeEventListener("homematch:rate-limit", limited);
      window.removeEventListener("homematch:retry-ready", retry);
    };
  }, []);
  useEffect(() => {
    const tick = () => setCooldownSeconds(Math.max(0, Math.ceil((cooldownUntil - Date.now()) / 1000)));
    tick();
    if (!cooldownUntil) return;
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [cooldownUntil]);
  const [connectionStatus, setConnectionStatus] = useState("connecting");
  const [showCallbackModal, setShowCallbackModal] = useState(false);
  const [chatbotEnabled, setChatbotEnabled] = useState(false);
  const [chatbotBusy, setChatbotBusy] = useState(false);
  const [chatMode, setChatMode] = useState("sale"); // "sale" = chat voi chuyen vien, "ai" = tro ly AI
  const aiEntryPending = useRef(searchParams.get('mode') === 'ai');
  const [callbackPhone, setCallbackPhone] = useState("");
  const [callbackSent, setCallbackSent] = useState(false);
  const [callbackBusy, setCallbackBusy] = useState(false);
  const [callbackError, setCallbackError] = useState("");
  const [confirmingId, setConfirmingId] = useState(null);
  const composerRef = useRef(null);
  const callbackDialogRef = useRef(null);
  const callbackPhoneRef = useRef(null);
  const sendingRef = useRef(false);
  const confirmingRef = useRef(false);
  const callbackBusyRef = useRef(false);
  const flow = useMemo(() => buyerFlow(messages), [messages]);

  useEffect(() => {
    if (isClosed) {
      setChatMode('sale');
      setShowCallbackModal(false);
    }
  }, [isClosed]);

  useEffect(() => {
    const dialog = callbackDialogRef.current;
    if (showCallbackModal && !dialog.open) {
      dialog.showModal();
      callbackPhoneRef.current?.focus();
    }
    else if (!showCallbackModal && dialog.open) dialog.close();
  }, [showCallbackModal]);

  useEffect(() => {
    if (!unitId) return;
    let active = true;
    api(`/catalog/properties/${unitId}`)
      .then((u) => { if (active) setUnitContext(u); })
      .catch((err) => console.error("Failed to load unit context:", err));
    return () => { active = false; };
  }, [unitId]);

  const chatContainerRef = useRef(null);
  const messagesEndRef = useRef(null);
  const isInitialMount = useRef(true);
  const sessionPromiseRef = useRef(null);

  // Controlled smooth scrolling scoped strictly to chat messages container to prevent window scrolling
  const scrollToBottom = useCallback((force = false) => {
    if (!chatContainerRef.current) return;
    const el = chatContainerRef.current;
    const isNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 150;
    if (force || isNearBottom) {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    }
  }, []);

  // 1. Session and conversation initialization
  useEffect(() => {
    let mounted = true;
    sessionReadyRef.current = false;
    const sessionPromise = createSessionOnce(unitId);
    sessionPromiseRef.current = sessionPromise;

    async function initSession() {
      try {
        const sess = await sessionPromise;
        if (!mounted) return;
        setConvId(sess.conversation_id);

        const conv = await api(`/conversations/${sess.conversation_id}`, "GET", undefined, undefined, "customer");
        if (!mounted) return;
        setConversation(previous => previous?.id === conv.id && previous.version > conv.version ? previous : conv);

        const res = await api(`/conversations/${sess.conversation_id}/messages`, "GET", undefined, undefined, "customer");
        if (!mounted) return;
        setMessages(res.messages || []);

        if (conv.status !== 'CLOSED' && unitId && (!res.messages || res.messages.length === 0)) {
          try {
            const u = await api(`/catalog/properties/${unitId}`);
            if (mounted) setUnitContext(u);
            const cmId = "cm-ctx-" + Date.now();
            await api(`/conversations/${sess.conversation_id}/messages`, "POST", {
              client_message_id: cmId,
              text: getPropertyInterestMessage(u)
            }, undefined, "customer");
            const refreshed = await api(`/conversations/${sess.conversation_id}/messages`, "GET", undefined, undefined, "customer");
            if (mounted) setMessages(refreshed.messages || []);
          } catch (err) { if (err.status === 429) throw err; }
        }
        sessionReadyRef.current = true;
        setConnectionStatus("connected");
      } catch (err) {
        if (err.status !== 429) console.error("Backend session API error:", err);
        if (mounted) {
          if (err.status === 429) {
            setConnectionStatus("paused");
            return;
          }
          setConnectionStatus("reconnecting");
          showToast("Đang kết nối lại phiên tư vấn cùng chuyên viên...", "warning");
        }
      }
    }

    initSession();
    return () => { mounted = false; };
  }, [unitId, sessionAttempt]);

  // 2. Real-time events without polling
  useEffect(() => {
    if (!convId) return;

    let active = true;
    const applyConversation = data => {
      if (!active) return;
      setConversation(previous => {
        if (previous?.version && data.version && data.version < previous.version) return previous;
        return {...previous, ...data};
      });
    };
    const refreshConversation = () => api(`/conversations/${convId}`, "GET", undefined, undefined, "customer").then(applyConversation).catch(() => {});
    const refreshMessages = () => api(`/conversations/${convId}/messages`, "GET", undefined, undefined, "customer").then(res => {
      if (active) setMessages(prev => mergeBuyerMessages(res.messages || [], prev));
    }).catch(() => {});

    const unsubscribe = subscribeToEvents(
      convId,
      (ev) => {
        if (!active) return;
        if (ev.type === "message.created") {
          setMessages((prev) => {
            const exists = prev.some(
              (m) => m.id === ev.data.id || m.client_message_id === ev.data.client_message_id
            );
            if (exists) {
              return prev.map((m) =>
                m.client_message_id === ev.data.client_message_id
                  ? { ...m, ...ev.data, optimistic: false, failed: false }
                  : m
              );
            }
            return [...prev, { ...ev.data, optimistic: false }];
          });
          scrollToBottom(false);
        } else if (ev.type === "reset_required") {
          refreshConversation();
          refreshMessages();
        } else if (
          ev.type === "criteria.updated" ||
          ev.type === "publication.updated" ||
          ev.type === "conversation.updated"
        ) {
          if (ev.type === 'conversation.updated' && ev.data.id === convId) applyConversation(ev.data);
          refreshConversation();
          refreshMessages();
        }
      },
      () => {
        setConnectionStatus("reconnecting");
      },
      (status) => {
        setConnectionStatus(status);
        if (status === 'connected') refreshConversation();
      },
      "customer"
    );

    return () => {
      active = false;
      unsubscribe();
    };
  }, [convId, scrollToBottom]);

  // Initial scroll into view & auto-scroll for new messages
  useEffect(() => {
    if (messages.length > 0) {
      if (isInitialMount.current) {
        if (chatContainerRef.current) {
          chatContainerRef.current.scrollTop = chatContainerRef.current.scrollHeight;
        }
        isInitialMount.current = false;
      } else {
        scrollToBottom(false);
      }
    }
  }, [messages.length, scrollToBottom]);

  // 3. Instant Optimistic Message Dispatch
  // Settings gate AI entry; changing views must not permanently hand off the conversation.
  useEffect(()=>{
    if(!convId || isClosed)return;
    let active=true;
    const refresh=()=>api('/customer/assistant-settings','GET',undefined,undefined,'customer').then(data=>{
      if (!active) return;
      const enabled = Boolean(data.enabled) && !data.handoff;
      setChatbotEnabled(enabled);
      if (!enabled && !chatbotBusy) setChatMode('sale');
      if (aiEntryPending.current) {
        aiEntryPending.current = false;
        if (enabled) setChatMode('ai');
        else showToast('Tư vấn AI hiện chưa khả dụng. Bạn có thể trao đổi với chuyên viên.', 'warning');
      }
    }).catch(()=>{if(active)setChatbotEnabled(false);});
    refresh();const timer=setInterval(refresh,5000);
    return ()=>{active=false;clearInterval(timer);};
  },[convId,chatbotBusy,isClosed]);

  const handleAssistantBusyChange = useCallback((busy) => {
    setChatbotBusy(busy);
    if (!busy && convId) {
      api(`/conversations/${convId}/messages`,'GET',undefined,undefined,'customer')
        .then(res => setMessages(prev => mergeBuyerMessages(res.messages || [], prev))).catch(() => {});
    }
  }, [convId]);

  async function handleAssistantHandoff() {
    if(!convId || isClosed)return;
    try {
      await api('/customer/assistant-handoff','POST',{},undefined,'customer');
      const res=await api(`/conversations/${convId}/messages`,'GET',undefined,undefined,'customer');
      setMessages(res.messages||[]);setChatMode('sale');
      const availability = await api('/customer/assistant-settings','GET',undefined,undefined,'customer');
      setChatbotEnabled(Boolean(availability.enabled) && !availability.handoff);
      showToast('Đã gửi yêu cầu cho chuyên viên. Bạn có thể tiếp tục tư vấn AI trong lúc chờ tiếp nhận.', 'success');
    } catch(err){showToast(err.message||'Không thể chuyển cho chuyên viên.', 'error');}
  }

  async function handleSend(e) {
    e.preventDefault();
    await sendCustomerMessage(inputText.trim());
  }

  async function sendCustomerMessage(text, retryMessage) {
    if (!text || isClosed || startingChatRef.current || sendingRef.current || cooldownUntil > Date.now()) return;
    sendingRef.current = true;
    setSending(true);

    let targetConvId = convId;
    if (!targetConvId && sessionPromiseRef.current) {
      try {
        const sess = await sessionPromiseRef.current;
        if (sess && sess.conversation_id) {
          targetConvId = sess.conversation_id;
          setConvId(targetConvId);
        }
      } catch (err) {
        console.error("Session initialization failed:", err);
      }
    }

    if (!targetConvId) {
      showToast("Đang kết nối phiên tư vấn, vui lòng thử lại sau giây lát...", "warning");
      sendingRef.current = false;
      setSending(false);
      return;
    }

    // Retry the same command identity: an uncertain response may already be persisted.
    const clientMessageId = retryMessage?.client_message_id || "cm-" + Date.now() + "-" + Math.random().toString(36).substring(2, 7);
    if (!retryMessage) setInputText("");

    const optimisticMsg = {
      id: "opt-" + clientMessageId,
      client_message_id: clientMessageId,
      sender_role: "CUSTOMER",
      kind: "TEXT",
      text,
      created_at: new Date().toISOString(),
      optimistic: true,
      failed: false
    };

    setMessages((prev) => retryMessage ? prev.map(message => message.client_message_id === clientMessageId ? { ...message, optimistic: true, failed: false } : message) : [...prev, optimisticMsg]);
    scrollToBottom(true);

    try {
      const saved = await api(`/conversations/${targetConvId}/messages`, "POST", {
        client_message_id: clientMessageId,
        text
      }, undefined, "customer");
      setMessages((prev) =>
        prev.map((m) => (m.client_message_id === clientMessageId ? { ...m, ...saved, optimistic: false, failed: false } : m))
      );
    } catch (err) {
      if (err.status === 409) {
        try {
          const fresh = await api(`/conversations/${targetConvId}`, 'GET', undefined, undefined, 'customer');
          if (fresh.status === 'CLOSED') {
            setConversation(fresh);
            setMessages(prev => prev.filter(message => message.client_message_id !== clientMessageId));
            setInputText(current => current ? `${text}\n${current}` : text);
            return;
          }
        } catch {}
      }
      if (err.status === 429) {
        if (retryMessage) setMessages(prev => prev.map(message => message.client_message_id === clientMessageId ? { ...message, failed: true, optimistic: false } : message));
        else {
          setMessages((prev) => prev.filter((m) => m.client_message_id !== clientMessageId));
          setInputText((current) => current ? `${text}\n${current}` : text);
        }
        return;
      }
      console.error("Failed to send message:", err);
      setMessages((prev) =>
        prev.map((m) => (m.client_message_id === clientMessageId ? { ...m, failed: true, optimistic: false } : m))
      );
      showToast("Chưa thể gửi tin nhắn. Nội dung đã được lưu lại để bạn thử gửi lại.", "error");
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  }

  async function handleConfirmCriteria(proposal) {
    if (!convId || isClosed || confirmingRef.current || inputText.trim() || cooldownUntil > Date.now() || flow.needsUpdate || proposal.proposal_id !== flow.proposal?.payload?.proposal_id) return;
    confirmingRef.current = true;
    setConfirmingId(proposal.proposal_id);
    try {
      const clientMessageId = "conf-" + Date.now();
      await api(`/conversations/${convId}/criteria/confirm`, "POST", {
        proposal_id: proposal.proposal_id,
        proposal_version: proposal.version,
        client_message_id: clientMessageId
      }, undefined, "customer");
      setMessages(prev => prev.map(message => message.kind === "CRITERIA_PROPOSAL" && message.payload?.proposal_id === proposal.proposal_id
        ? { ...message, payload: { ...message.payload, status: "CONFIRMED" } } : message));
      showToast("Đã xác nhận nhu cầu. Chuyên viên sẽ kiểm tra đề xuất trước khi gửi đến bạn.", "success");
      api(`/conversations/${convId}/messages`, "GET", undefined, undefined, "customer")
        .then(res => setMessages(prev => mergeBuyerMessages(res.messages || [], prev)))
        .catch(() => showToast("Đã xác nhận nhu cầu, nhưng chưa tải được tin nhắn mới.", "warning"));
    } catch (err) {
      showToast(err.message || "Không thể xác nhận tiêu chí.", "error");
    } finally {
      confirmingRef.current = false;
      setConfirmingId(null);
    }
  }

  function editCriteria() {
    if (isClosed) return;
    setInputText(current => current || "Tôi muốn sửa nhu cầu: ");
    composerRef.current?.focus();
  }

  // Suy ra tu lich su tin nhan (kind=INTEREST) thay vi giu state rieng — ben hon (con dung sau khi
  // tai lai trang) va luon khop voi du lieu that tren server. Key = publication_id + unit_id vi 1
  // can co the xuat hien lai o 1 de xuat khac sau nay, khong nen an nham.
  const interestedUnits = useMemo(() => {
    const set = new Set();
    for (const m of messages) {
      if (m.kind === "INTEREST" && m.payload?.publication_id && m.payload?.unit_id) {
        set.add(`${m.payload.publication_id}:${m.payload.unit_id}`);
      }
    }
    return set;
  }, [messages]);

  async function handleInterest(publicationId, targetUnitId) {
    if (!convId || isClosed || cooldownUntil > Date.now()) return;
    try {
      const clientMessageId = "int-" + Date.now();
      await api(`/conversations/${convId}/interest`, "POST", {
        publication_id: publicationId,
        unit_id: targetUnitId,
        client_message_id: clientMessageId
      }, undefined, "customer");
      const res = await api(`/conversations/${convId}/messages`, "GET", undefined, undefined, "customer");
      setMessages(res.messages || []);
      showToast(`Đã ghi nhận bạn quan tâm căn hộ ${targetUnitId}!`, "success");
    } catch (err) {
      showToast(err.message || "Không thể ghi nhận quan tâm.", "error");
    }
  }

  async function handleCallbackSubmit(e) {
    e.preventDefault();
    if (!callbackPhone || !convId || isClosed || callbackBusyRef.current || cooldownUntil > Date.now()) return;
    callbackBusyRef.current = true;
    setCallbackBusy(true);
    setCallbackError("");
    const normalizedPhone = callbackPhone.replace(/[ ()-]/g, "");
    if (!/^\+?\d+$/.test(normalizedPhone) || normalizedPhone.length < 9 || normalizedPhone.length > 15) {
      setCallbackError("Nhập số điện thoại có 9–15 ký tự sau khi bỏ dấu cách, có thể bắt đầu bằng +.");
      callbackBusyRef.current = false;
      setCallbackBusy(false);
      return;
    }

    try {
      const clientMessageId = "cb-" + Date.now();
      await api(`/conversations/${convId}/callback`, "POST", {
        phone: normalizedPhone,
        consent: true,
        client_message_id: clientMessageId
      }, undefined, "customer");
      setCallbackSent(true);
      setCallbackPhone("");
      api(`/conversations/${convId}/messages`, "GET", undefined, undefined, "customer")
        .then(res => setMessages(prev => mergeBuyerMessages(res.messages || [], prev)))
        .catch(() => showToast("Yêu cầu đã được ghi nhận, nhưng chưa tải được tin nhắn mới.", "warning"));
    } catch (err) {
      setCallbackError(err.message || "Chưa thể gửi yêu cầu. Số điện thoại đã được lưu để bạn thử lại.");
    } finally {
      callbackBusyRef.current = false;
      setCallbackBusy(false);
    }
  }

  async function startNewChat() {
    if (!isClosed || startingChatRef.current || sendingRef.current || confirmingRef.current || callbackBusyRef.current || cooldownUntil > Date.now()) return;
    startingChatRef.current = true;
    setStartingChat(true);
    setNewChatError('');
    try {
      const session = await createSessionOnce(unitId, {newChat:true});
      if (session.conversation_id === convId) throw new Error('Chưa thể tạo cuộc trò chuyện mới. Vui lòng thử lại.');
      setConvId(null);
      setConversation(null);
      setMessages([]);
      setChatMode('sale');
      setChatbotEnabled(false);
      setChatbotBusy(false);
      setCallbackSent(false);
      isInitialMount.current = true;
      setSessionAttempt(old => old + 1);
    } catch (error) {
      setNewChatError(error.message || 'Chưa thể tạo cuộc trò chuyện mới. Vui lòng thử lại.');
    } finally {
      startingChatRef.current = false;
      setStartingChat(false);
    }
  }

  const assigned = Boolean(conversation?.assigned_sale_id || conversation?.assigned_sale);
  const specialistName = assigned
    ? (conversation.assigned_sale_name && conversation.assigned_sale_name.toLowerCase() !== "sale"
      ? conversation.assigned_sale_name
      : "Chuyên viên HomeMatch")
    : "Chờ chuyên viên tiếp nhận";
  const sessionStatus = isClosed ? "Cuộc trò chuyện đã đóng" : connectionStatus === "connected" ? "Đã kết nối phiên tư vấn" : connectionStatus === "paused" ? "Phiên tư vấn tạm dừng" : connectionStatus === "disconnected" ? "Phiên tư vấn đã ngắt" : "Đang kết nối phiên tư vấn";

  return (
    <main className="buyer-chat-page">
      <div className="chat-container">
        {cooldownSeconds > 0 && <div className="connection-banner" role="status">
          Vui lòng chờ {cooldownSeconds} giây trước khi gửi tiếp. Nội dung soạn thảo vẫn được giữ nguyên.
        </div>}
        {connectionStatus === "paused" && cooldownSeconds === 0 && <div className="connection-banner">
          <button type="button" className="btn btn-outline" onClick={() => setSessionAttempt((old) => old + 1)}>Kết nối lại phiên tư vấn</button>
        </div>}
        {/* Connection Status Banners */}
        {!isClosed && connectionStatus === "reconnecting" && (
          <div className="connection-banner reconnecting" role="status">
            <span className="material-symbols-outlined" style={{ fontSize: "16px" }}>sync</span>
            <span>Tạm thời mất kết nối với phiên tư vấn. Nội dung chưa gửi vẫn được lưu an toàn.</span>
            {!sessionReadyRef.current && <button type="button" className="btn btn-outline" onClick={() => setSessionAttempt(old => old + 1)}>Thử kết nối lại</button>}
          </div>
        )}
        {conversation && !isClosed && !assigned && (
          <div className="connection-banner waiting">
            <span className="material-symbols-outlined" style={{ fontSize: "16px" }}>support_agent</span>
            <span>Đang chờ chuyên viên HomeMatch tiếp nhận. Bạn có thể gửi trước yêu cầu tìm nhà tại đây.</span>
          </div>
        )}

        {/* Chat Header */}
        <div className="chat-header">
          <div className="chat-partner">
            <div className="consultant-avatar" style={{ width: "42px", height: "42px", fontSize: "1rem" }}>
              {specialistName.substring(0, 1)}
            </div>
            <div className="chat-partner-copy">
              <div className="chat-partner-name">
                <strong style={{ fontSize: "0.95rem" }}>{specialistName}</strong>
              </div>
              <span className="chat-session-status" role="status">{sessionStatus}</span>
            </div>
          </div>

          <div className="buyer-chat-actions">
            <button
              disabled={isClosed}
              onClick={() => { setCallbackSent(false); setCallbackError(""); setShowCallbackModal(true); }}
              className="btn btn-outline"
              style={{ fontSize: "0.8rem", padding: "0.35rem 0.75rem", display: "inline-flex", alignItems: "center", gap: "0.3rem" }}
            >
              <span aria-hidden="true" className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>call</span>
              <span>Yêu cầu gọi lại</span>
            </button>
            <button
              type="button"
              disabled={isClosed || (!chatbotEnabled&&chatMode!=='ai')}
              onClick={() => setChatMode(mode => mode === 'ai' ? 'sale' : 'ai')}
              className={chatMode === "ai" ? "btn btn-primary" : "btn btn-outline"}
              style={{ fontSize: "0.8rem", padding: "0.35rem 0.75rem", display: "inline-flex", alignItems: "center", gap: "0.3rem" }}
            >
              <span aria-hidden="true" className="material-symbols-outlined" style={{ fontSize: "16px" }}>{chatMode === "ai" ? "support_agent" : "smart_toy"}</span>
              <span>{chatMode === "ai" ? "Chat với chuyên viên" : "Tư vấn AI"}</span>
            </button>
          </div>
        </div>

        {/* Property Context Bar if user came from a property */}
        {unitContext && (
          <div className="context-bar">
            <span style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
              <span aria-hidden="true" className="material-symbols-outlined text-secondary" style={{ fontSize: "16px" }}>apartment</span>
              <span>
                <strong>Đang trao đổi về căn:</strong> {getPropertyDisplayName(unitContext)}
                {unitContext.project_name ? ` · Dự án ${unitContext.project_name}` : ""}
                {unitContext.id ? ` · Mã căn ${unitContext.id}` : ""}
                {unitContext.price != null ? ` · ${formatBillion(unitContext.price)}` : ""}
              </span>
            </span>
            <Link href={`/homes/${unitContext.id}`} style={{ fontWeight: 600, textDecoration: "underline" }}>
              Xem lại chi tiết
            </Link>
          </div>
        )}

        {!isClosed && chatMode === "ai" ? (
          <CustomerAssistant conversationId={convId} onHandoff={handleAssistantHandoff} onBusyChange={handleAssistantBusyChange} />
        ) : (<>
        {/* Messages Stream */}
        <div className="chat-messages" ref={chatContainerRef} role="log" aria-label="Nội dung tư vấn" aria-live="polite" aria-relevant="additions text">
          {messages.length === 0 && !isClosed && (
            <div style={{ textAlign: "center", padding: "3rem 1.5rem", color: "var(--tertiary)", fontSize: "0.92rem" }}>
              <span className="material-symbols-outlined text-secondary" style={{ fontSize: "36px", marginBottom: "0.5rem", display: "inline-block" }}>
                forum
              </span>
              <p style={{ fontWeight: 600, color: "var(--primary)", marginBottom: "0.25rem" }}>
                Bạn đang tìm một căn hộ như thế nào?
              </p>
              <p style={{ maxWidth: "420px", margin: "0 auto", fontSize: "0.85rem" }}>
                Ví dụ: “Tôi tìm căn 2 phòng ngủ ở Thủ Đức, ngân sách khoảng 3 tỷ, cần gần trường học.” Bạn trao đổi với chuyên viên; AI hỗ trợ phân tích, và bạn được kiểm tra nhu cầu trước khi nhận đề xuất.
              </p>
            </div>
          )}

          {messages.map(msg => {
            if (msg.sender_role === 'ASSISTANT' && msg.kind === 'TEXT') {
              return <AssistantBubble key={msg.id} msg={{ ...msg.payload, text: msg.text }} />;
            }
            if (msg.sender_role === "SYSTEM" || msg.kind === "SYSTEM") {
              return (
                <div key={msg.id} className="message-bubble msg-system">
                  {msg.text}
                </div>
              );
            }
            if (msg.sender_role === "CUSTOMER") {
              return (
                <div key={msg.id} className="buyer-message-row buyer-customer-row">
                  <div className="message-bubble msg-customer buyer-message-bubble">
                    <div className="buyer-message-text">{msg.text}</div>
                    <div className="msg-status-indicator">
                      {msg.created_at && (
                        <span style={{ fontSize: "0.68rem", opacity: 0.8, marginRight: "0.4rem" }}>
                          {formatTime(msg.created_at)}
                        </span>
                      )}
                      <span role={msg.failed ? "alert" : undefined}>{msg.failed ? (isClosed ? "Chưa xác nhận gửi thành công · Cuộc trò chuyện đã đóng" : "Chưa xác nhận gửi thành công") : msg.optimistic ? "Đang gửi..." : "✓ Đã gửi"}</span>
                    </div>
                    {msg.failed && !isClosed && <div className="failed-message-actions">
                      <button type="button" onClick={() => sendCustomerMessage(msg.text, msg)} disabled={sending || cooldownSeconds > 0}>Thử gửi lại</button>
                    </div>}
                  </div>
                </div>
              );
            }
            if (msg.sender_role === "SALE") {
              const displayName = (!msg.sender_name || msg.sender_name.toLowerCase() === "sale")
                ? specialistName
                : msg.sender_name;

              return (
                <div key={msg.id} className="buyer-message-row buyer-sale-row">
                  {msg.kind === "TEXT" && (
                    <div style={{ display: "flex", gap: "0.65rem", alignItems: "flex-start" }}>
                      <div className="consultant-avatar" style={{ width: "34px", height: "34px", fontSize: "0.85rem", flexShrink: 0, marginTop: "2px" }}>
                        {displayName.substring(0, 1).toUpperCase()}
                      </div>
                      <div className="message-bubble msg-sale-modern buyer-message-bubble">
                        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", marginBottom: "0.25rem" }}>
                          <strong style={{ fontSize: "0.82rem", color: "var(--primary)" }}>{displayName}</strong>
                          <span style={{
                            fontSize: "0.68rem",
                            background: "var(--primary-light)",
                            color: "var(--primary)",
                            padding: "0.1rem 0.45rem",
                            borderRadius: "9999px",
                            fontWeight: 600
                          }}>
                            Chuyên viên HomeMatch
                          </span>
                        </div>
                        <div className="buyer-message-text" style={{ fontSize: "0.92rem", lineHeight: 1.55 }}>
                          {msg.text}
                        </div>
                        {msg.created_at && (
                          <div style={{ fontSize: "0.68rem", color: "var(--tertiary)", marginTop: "0.35rem", textAlign: "right" }}>
                            {formatTime(msg.created_at)}
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  {msg.kind === "CRITERIA_PROPOSAL" && (
                    <div style={{ width: "100%", margin: "0.4rem 0" }}>
                      <CriteriaCard
                        profile={msg.payload?.profile}
                        confirmed={msg.payload?.status === "CONFIRMED" || messages.some(message => message.kind === "CRITERIA_CONFIRMED" && message.payload?.proposal_id === msg.payload?.proposal_id)}
                        onConfirm={() => handleConfirmCriteria(msg.payload)}
                        onEdit={isClosed ? undefined : editCriteria}
                        current={msg.payload?.proposal_id === flow.proposal?.payload?.proposal_id && !flow.needsUpdate && !["SUPERSEDED", "STALE"].includes(msg.payload?.status)}
                        version={msg.payload?.version}
                        busy={confirmingId === msg.payload?.proposal_id}
                        disabled={isClosed || cooldownSeconds > 0 || sending || Boolean(inputText.trim())}
                        isCustomer={true}
                      />
                    </div>
                  )}

                  {msg.kind === "RECOMMENDATION" && (
                    <RecommendationCard
                      msg={msg}
                      displayName={displayName}
                      interestedUnits={interestedUnits}
                      onInterest={handleInterest}
                      conversationId={convId}
                      closed={isClosed}
                    />
                  )}
                </div>
              );
            }
            return null;
          })}

          <div ref={messagesEndRef} />
        </div>

        {/* Chat Composer */}
        {isClosed ? <section className="chat-closed-notice" aria-label="Cuộc trò chuyện đã đóng">
          <div role="status">
            <h2>Cuộc trò chuyện đã đóng</h2>
            <p>Bạn có thể xem lại lịch sử ở trên. Để tiếp tục tư vấn, hãy bắt đầu cuộc trò chuyện mới.</p>
            {inputText.trim() && <p>Nội dung chưa gửi sẽ được giữ trong ô soạn thảo của cuộc trò chuyện mới.</p>}
          </div>
          {newChatError && <p role="alert">{newChatError}</p>}
          <button type="button" className="btn btn-primary" disabled={startingChat || sending || callbackBusy || Boolean(confirmingId) || cooldownSeconds > 0} onClick={startNewChat}>{startingChat ? 'Đang tạo cuộc trò chuyện…' : 'Bắt đầu cuộc trò chuyện mới'}</button>
        </section> : <form className="chat-composer" onSubmit={handleSend}>
          <input
            ref={composerRef}
            type="text"
            aria-label="Nội dung trao đổi cùng chuyên viên"
            maxLength={5000}
            placeholder="Nhập nội dung trao đổi cùng chuyên viên (nhấn Enter để gửi)..."
            value={inputText}
            onChange={e => setInputText(e.target.value)}
            disabled={sending}
          />
          <button
            type="submit"
            className="btn btn-primary buyer-send-button"
            disabled={sending || !inputText.trim() || cooldownSeconds > 0}
          >
            <span>{sending ? "Đang gửi..." : cooldownSeconds > 0 ? "Vui lòng chờ" : "Gửi"}</span>
            <span aria-hidden="true" className="material-symbols-outlined" style={{ fontSize: "16px" }}>send</span>
          </button>
        </form>}
        </>)}
      </div>

      <dialog ref={callbackDialogRef} className="buyer-callback-dialog" aria-labelledby="callback-title" aria-describedby="callback-description" onClose={() => setShowCallbackModal(false)} onCancel={() => setShowCallbackModal(false)}>
        <div className="callback-heading">
          <h2 id="callback-title">Yêu cầu chuyên viên gọi lại</h2>
          <button type="button" aria-label="Đóng yêu cầu gọi lại" onClick={() => setShowCallbackModal(false)} className="btn btn-outline"><span className="material-symbols-outlined" aria-hidden="true">close</span></button>
        </div>
        <p id="callback-description">Chuyên viên sẽ liên hệ tư vấn trực tiếp theo số điện thoại bạn cung cấp.</p>
        {callbackSent ? <div role="status" className="callback-success"><p>Đã ghi nhận yêu cầu gọi lại.</p><p>Bạn có thể tiếp tục trao đổi trong cuộc tư vấn.</p><button type="button" className="btn btn-primary" onClick={() => setShowCallbackModal(false)}>Tiếp tục trao đổi</button></div> :
          <form onSubmit={handleCallbackSubmit}>
            <label htmlFor="callback-phone">Số điện thoại để chuyên viên liên hệ</label>
            <input ref={callbackPhoneRef} id="callback-phone" type="tel" autoComplete="tel" value={callbackPhone} onChange={event => setCallbackPhone(event.target.value)} pattern="[+0-9 ()-]{8,20}" maxLength={20} placeholder="Ví dụ: 0912 345 678" aria-describedby="callback-phone-help" required />
            <p id="callback-phone-help">Có thể nhập dấu cách hoặc mã quốc gia, ví dụ +84.</p>
            {!convId && <p role="status">Hệ thống đang kết nối phiên tư vấn. Số điện thoại bạn nhập vẫn được giữ nguyên.</p>}
            {callbackError && <p role="alert">{callbackError}</p>}
            <div className="buyer-criteria-actions"><button type="button" onClick={() => setShowCallbackModal(false)} className="btn btn-outline">Hủy</button><button type="submit" className="btn btn-primary" disabled={!convId || callbackBusy || cooldownSeconds > 0}>{callbackBusy ? "Đang gửi yêu cầu..." : "Gửi yêu cầu"}</button></div>
          </form>}
      </dialog>
    </main>
  );
}

export default function ChatPage() {
  return (
    <Suspense fallback={<div className="section"><p>Đang kết nối phiên tư vấn...</p></div>}>
      <ChatInner />
    </Suspense>
  );
}
