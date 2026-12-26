"use client";

import React, { useState, useEffect, useCallback, useRef, useLayoutEffect } from "react";
import { useStaff } from "../../../components/StaffShell";
import { api } from "../../../lib/api";
import { subscribeToEvents } from "../../../lib/conversation";
import CriteriaCard from "../../../components/CriteriaCard";
import Recommendation from "../../../components/Recommendation";
import ConsultationWorkflow, { SaleIntake } from '../../../components/ConsultationWorkflow';
import { hasUnsavedWorkflow } from '../../../lib/workflow-drafts';
import { CopilotCard, SaleAiPanel, useSaleAi } from "../../../components/SaleAI";
import "../sale-ai.css";

export default function StaffChatPage() {
  const { user, refreshSession } = useStaff();
  const isSale = user?.tenant_mode ? !!user.sales_capability : user?.role === "SALE";

  // Queue state
  const [mobileView, setMobileView] = useState("inbox");
  const [nearLatest, setNearLatest] = useState(true);
  const initialScroll = useRef(false);
  const olderScroll = useRef(null);
  const readPositions = useRef(new Map());
  const [queueTab, setQueueTab] = useState("assigned"); // "assigned" | "unassigned"
  const [conversations, setConversations] = useState([]);
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(null);
  const [offset, setOffset] = useState(0);
  const [loadingQueue, setLoadingQueue] = useState(true);
  const [queueError, setQueueError] = useState(null);

  // Active conversation state
  const [selectedId, setSelectedId] = useState(null);
  const [selectedMeta, setSelectedMeta] = useState(null);
  const [messages, setMessages] = useState([]);
  const [nextBeforeSeq, setNextBeforeSeq] = useState(null);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [claiming, setClaiming] = useState(false);
  const [closing, setClosing] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  // Composer state
  const [composerText, setComposerText] = useState("");
  const [clientMessageId, setClientMessageId] = useState("");
  const [sendingMessage, setSendingMessage] = useState(false);

  // Sale AI (sale_ai/): Copilot sau moi tin khach + tim can
  const ai = useSaleAi(selectedMeta?.assigned_sale && selectedMeta.status==='OPEN' ? selectedId : null, messages);

  // Race condition protection
  const queueGeneration = useRef(0);
  const requestGenRef = useRef(0);
  const selectedRef = useRef(selectedId); selectedRef.current = selectedId;
  const savedDrafts = useRef(new Map());
  const workflowDrafts = useRef(new Map());
  useEffect(()=>{
    const warn=event=>{if(hasUnsavedWorkflow(workflowDrafts.current)){event.preventDefault();event.returnValue='';}};
    window.addEventListener('beforeunload',warn);
    return()=>window.removeEventListener('beforeunload',warn);
  },[]);
  const [closeReason,setCloseReason] = useState("MANUAL_CONTINUATION");
  const [closeNote,setCloseNote] = useState("");
  const commandKeys = useRef(new Map());
  const retryKey = (action, payload) => {
    const identity = JSON.stringify([action, payload]);
    if (!commandKeys.current.has(identity)) commandKeys.current.set(identity, crypto.randomUUID());
    return commandKeys.current.get(identity);
  };
  const composerRef = useRef({ text: composerText, id: clientMessageId }); composerRef.current = { text: composerText, id: clientMessageId };
  const sendLock = useRef(false);
  useEffect(() => () => { ++requestGenRef.current; ++queueGeneration.current; }, []);
  const messagesEndRef = useRef(null);
  const scrollContainerRef = useRef(null);

  // 1. Load Queue
  const loadQueue = useCallback(async (off = offset) => {
    if (!isSale) return;
    const generation = ++queueGeneration.current;
    try {
      const res = await api(`/sale/conversations?limit=50&offset=${off}&queue=${queueTab}`);
      if(generation !== queueGeneration.current)return;
      setConversations(previous => (res.conversations || []).map(item => {
        const local = previous.find(row => row.id === item.id);
        return local?.version > item.version ? {...item, status:local.status, version:local.version} : item;
      }));
      setTotal(res.total || 0);
      setNextOffset(res.next_offset);
      setQueueError(null);
    } catch (err) {
      if(generation !== queueGeneration.current)return;
      if([401,403].includes(err.status))setConversations([]);
      setQueueError(err.message || "Không thể tải danh sách hội thoại.");
    } finally {
      if(generation === queueGeneration.current)setLoadingQueue(false);
    }
  }, [isSale, offset, queueTab]);

  // Polling queue every 5 seconds while visible
  useEffect(() => {
    if (!isSale) return;
    loadQueue(offset);

    const interval = setInterval(() => {
      if (typeof document !== "undefined" && !document.hidden) {
        loadQueue(offset);
      }
    }, 5000);

    return () => clearInterval(interval);
  }, [isSale, loadQueue, offset]);

  // 2. Select conversation
  const selectConversation = useCallback(async (conv) => {
    const currentGen = ++requestGenRef.current;
    if (selectedRef.current) savedDrafts.current.set(selectedRef.current, composerRef.current);
    selectedRef.current = conv.id;
    const saved = savedDrafts.current.get(conv.id);
    setComposerText(saved?.text || ""); setClientMessageId(saved?.id || "");
    setLoadingOlder(false); setLoadingMessages(false);
    setClaiming(false); setClosing(false); setSendingMessage(false);
    setConfirmClose(false);
    setCloseNote('');setCloseReason('MANUAL_CONTINUATION');
    setSelectedId(conv.id);
    setMobileView("conversation"); setNearLatest(true); initialScroll.current = true;
    setSelectedMeta(conv);
    setMessages([]);
    setNextBeforeSeq(null);
    setErrorMsg(null);

    // If unassigned, do not fetch messages or connect SSE
    if (!conv.assigned_sale) {
      return;
    }

    setLoadingMessages(true);
    try {
      // Fetch metadata and transcript
      const [meta, msgsRes] = await Promise.all([
        api(`/conversations/${conv.id}`, "GET", undefined, undefined, "SALE"),
        api(`/conversations/${conv.id}/messages`, "GET", undefined, undefined, "SALE"),
      ]);

      if (currentGen !== requestGenRef.current) return;

      setSelectedMeta(meta);
      const sorted = (msgsRes.messages || []).slice().sort((a, b) => a.seq - b.seq);
      setMessages(sorted);
      setNextBeforeSeq(msgsRes.next_before_seq ?? null);
    } catch (err) {
      if (currentGen !== requestGenRef.current) return;
      if (err.status === 401) {
        await refreshSession();
      } else if (err.status === 403) {
        setSelectedId(null);
        setSelectedMeta(null);
      } else {
        setErrorMsg(err.message || "Không thể tải tin nhắn.");
      }
    } finally {
      if (currentGen === requestGenRef.current) {
        setLoadingMessages(false);
      }
    }
  }, [refreshSession]);

  // 3. SSE Live updates
  useEffect(() => {
    if (!selectedId || !selectedMeta?.assigned_sale || !isSale) return;

    let active = true;
    const generation = requestGenRef.current;
    const unsubscribe = subscribeToEvents(
      selectedId,
      (ev) => {
        if(!active || generation !== requestGenRef.current)return;
        if (ev.type === "access.revoked") {
          ++requestGenRef.current; selectedRef.current = null;
          setSelectedId(null);
          setSelectedMeta(null);
          setMessages([]);
          loadQueue();
          return;
        }

        if (
          ["message.created", "criteria.updated", "publication.updated", "conversation.updated"].includes(ev.type)
        ) {
          // Refresh metadata and latest messages
          api(`/conversations/${selectedId}`, "GET", undefined, undefined, "SALE")
            .then((freshMeta) => {
              if (!active || generation !== requestGenRef.current) return;
              setSelectedMeta((prev) => prev?.version > freshMeta.version ? prev : ({ ...prev, ...freshMeta }));
            })
            .catch(() => {});

          api(`/conversations/${selectedId}/messages`, "GET", undefined, undefined, "SALE")
            .then((msgsRes) => {
              if (!active || generation !== requestGenRef.current) return;
              setMessages((prev) => {
                const latestMap = new Map();
                for (const m of prev) {
                  latestMap.set(m.id || `c-${m.client_message_id || m.seq}`, m);
                }
                for (const m of msgsRes.messages || []) {
                  latestMap.set(m.id || `c-${m.client_message_id || m.seq}`, m);
                }
                return Array.from(latestMap.values()).sort((a, b) => a.seq - b.seq);
              });
            })
            .catch(() => {});
        }
      },
      (err) => {
        if (err?.status === 401) refreshSession();
      },
      undefined,
      "SALE"
    );

    return () => {
      active = false; unsubscribe();
    };
  }, [selectedId, selectedMeta?.assigned_sale, isSale, refreshSession, loadQueue]);

  // Load older messages
  const loadOlderMessages = async () => {
    if (!selectedId || nextBeforeSeq === null || loadingOlder) return;
    const actionGeneration = requestGenRef.current;
    setLoadingOlder(true);
    try {
      const res = await api(`/conversations/${selectedId}/messages?before_seq=${nextBeforeSeq}`, "GET", undefined, undefined, "SALE");
      if(actionGeneration !== requestGenRef.current)return;
      const older = res.messages || [];
      const el = scrollContainerRef.current;
      if (el) olderScroll.current = {height: el.scrollHeight, top: el.scrollTop};
      setMessages((prev) => {
        const idSet = new Set(prev.map((m) => m.id));
        const newOnes = older.filter((m) => !idSet.has(m.id));
        return [...newOnes, ...prev].sort((a, b) => a.seq - b.seq);
      });
      setNextBeforeSeq(res.next_before_seq ?? null);
    } catch (err) {
      if(actionGeneration !== requestGenRef.current)return;
      setErrorMsg("Lỗi tải tin nhắn cũ: " + err.message);
    } finally {
      if(actionGeneration !== requestGenRef.current)return;
      setLoadingOlder(false);
    }
  };

  // Claim conversation
  const handleClaim = async () => {
    if (!selectedMeta || claiming) return;
    const actionGeneration = requestGenRef.current;
    setClaiming(true);
    setErrorMsg(null);
    try {
      const idempotencyKey = retryKey("handleClaim", [selectedMeta.id, selectedMeta.version]);
      await api(`/conversations/${selectedMeta.id}/claim`, "POST", {
        version: selectedMeta.version,
        idempotency_key: idempotencyKey,
      });
      if(actionGeneration !== requestGenRef.current)return;
      await loadQueue();
      if(actionGeneration !== requestGenRef.current)return;
      // Refetch conversation as assigned
      await selectConversation({ ...selectedMeta, assigned_sale: user.id });
      if(actionGeneration !== requestGenRef.current)return;
    } catch (err) {
      if(actionGeneration !== requestGenRef.current)return;
      setErrorMsg(err.message || "Không thể tiếp nhận cuộc tư vấn.");
    } finally {
      if(actionGeneration !== requestGenRef.current)return;
      setClaiming(false);
    }
  };

  // Send message
  const handleSendMessage = async (e) => {
    e.preventDefault();
    const textToSend = composerText.trim();
    if (!textToSend || sendLock.current || !selectedId || closing || selectedMeta?.status !== 'OPEN') return;
    sendLock.current = true; const selected = selectedId; const generation = requestGenRef.current;

    setSendingMessage(true);
    setErrorMsg(null);

    const msgId = clientMessageId || crypto.randomUUID();
    if (!clientMessageId) {
      setClientMessageId(msgId);
    }

    try {
      await api(`/conversations/${selectedId}/messages`, "POST", {
        text: textToSend,
        client_message_id: msgId,
      });
      savedDrafts.current.delete(selected);
      if(generation !== requestGenRef.current)return;
      // Clear composer on success
      setComposerText("");
      setClientMessageId("");
      // A successful write remains successful if its follow-up read is unavailable.
      try {
        const msgsRes = await api(`/conversations/${selected}/messages`, "GET", undefined, undefined, "SALE");
        if(generation === requestGenRef.current)setMessages(msgsRes.messages?.slice().sort((a, b) => a.seq - b.seq) || []);
      } catch { if(generation === requestGenRef.current)setErrorMsg("Tin nhắn đã gửi. Chưa tải được lịch sử mới; kiểm tra lại kết nối."); }
    } catch (err) {
      savedDrafts.current.set(selected, {text:textToSend,id:msgId});
      if(generation === requestGenRef.current)setErrorMsg(err.message || "Không thể gửi tin nhắn. Bạn có thể nhấn Gửi lại.");
      // Keeps composerText and clientMessageId for retry
    } finally {
      sendLock.current = false; if(generation === requestGenRef.current)setSendingMessage(false);
    }
  };

  // Close conversation
  const handleClose = async () => {
    if (!selectedMeta || closing || sendingMessage || selectedMeta.status !== 'OPEN') return;

    const actionGeneration = requestGenRef.current;
    setClosing(true);
    setErrorMsg(null);
    let acknowledged=false;
    try {
      const idempotencyKey = retryKey("handleClose", [selectedMeta.id, selectedMeta.version,closeReason,closeNote]);
      const closed = await api(`/conversations/${selectedMeta.id}/close`, "POST", {
        version: selectedMeta.version,
        idempotency_key: idempotencyKey,
        ...(selectedMeta.consultation_workflow?{reason:closeReason,note:closeNote}:{}),
      });
      acknowledged=true;
      if(actionGeneration !== requestGenRef.current)return;
      setSelectedMeta(previous => ({...previous, ...closed, status:'CLOSED'}));
      setConversations(previous => previous.map(item => item.id===selectedMeta.id ? {...item,...closed,status:'CLOSED'} : item));
      setConfirmClose(false);
      savedDrafts.current.delete(selectedMeta.id);
      setComposerText(''); setClientMessageId('');
      await loadQueue();
    } catch (err) {
      if(actionGeneration !== requestGenRef.current)return;
      setErrorMsg(acknowledged ? "Thao tác đã được ghi nhận. Chưa tải được trạng thái mới; kiểm tra lại trước khi gửi thêm." : err.message || "Không thể đóng cuộc tư vấn.");
      if (!acknowledged && err.status===409) {
        try {
          const fresh=await api(`/conversations/${selectedMeta.id}`, 'GET', undefined, undefined, 'SALE');
          if(actionGeneration===requestGenRef.current) {
            setSelectedMeta(fresh);
            if(fresh.status==='CLOSED')setConfirmClose(false);
          }
        } catch { /* Keep the error and original retry identity if refresh fails. */ }
      }
    } finally {
      if(actionGeneration !== requestGenRef.current)return;
      setClosing(false);
    }
  };

  // Filtered queue items
  const filteredQueue = conversations.filter((c) => {
    if (queueTab === "assigned") return Boolean(c.assigned_sale);
    return !c.assigned_sale;
  });

  const lastSeq = messages.at(-1)?.seq || 0;
  const latestId = messages.at(-1)?.id;
  useLayoutEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    if (olderScroll.current) {
      el.scrollTop = olderScroll.current.top + el.scrollHeight - olderScroll.current.height;
      olderScroll.current = null;
    } else if (initialScroll.current || nearLatest) {
      el.scrollTop = el.scrollHeight;
      if (!loadingMessages && messages.length) initialScroll.current = false;
    }
  }, [messages, mobileView, loadingMessages]);

  useEffect(() => {
    if (!selectedId || !selectedMeta?.assigned_sale || loadingMessages || !lastSeq || !nearLatest) return;
    let active = true;
    let busy = false;
    const acknowledge = async () => {
      if (document.hidden || !document.hasFocus() || busy || mobileView !== 'conversation' || (readPositions.current.get(selectedId) || 0) >= lastSeq) return;
      const el = scrollContainerRef.current;
      if (!el || el.getClientRects().length === 0 || el.scrollHeight - el.scrollTop - el.clientHeight > 48) return;
      busy = true;
      try {
        await api(`/conversations/${selectedId}/read`, 'POST', {through_seq: lastSeq}, undefined, 'SALE');
        if (!active) return;
        readPositions.current.set(selectedId, lastSeq);
        loadQueue(); window.dispatchEvent(new Event('hm-chat-read'));
      } catch { /* Keep the server's unread state until acknowledgement succeeds. */ }
      finally { busy = false; }
    };
    acknowledge();
    const timer = setInterval(acknowledge, 5000);
    window.addEventListener('focus', acknowledge); document.addEventListener('visibilitychange', acknowledge);
    return () => {active = false; clearInterval(timer); window.removeEventListener('focus', acknowledge); document.removeEventListener('visibilitychange', acknowledge);};
  }, [selectedId, selectedMeta?.assigned_sale, lastSeq, nearLatest, mobileView, loadingMessages, loadQueue]);

  const roleName = role => ({CUSTOMER:'Khách hàng', SALE:'Chuyên viên', ASSISTANT:'Trợ lý AI', SYSTEM:'Hệ thống'})[role] || 'Thông báo';
  const time = value => value ? new Date(value).toLocaleTimeString('vi-VN', {hour:'2-digit', minute:'2-digit'}) : '';
  const inboxTime = value => value ? new Date(value).toLocaleTimeString('vi-VN', {hour:'2-digit', minute:'2-digit', second:'2-digit', timeZone:'Asia/Ho_Chi_Minh'}) : 'Chưa có';
  const inboxDate = value => value ? new Date(value).toLocaleDateString('vi-VN', {day:'2-digit', month:'2-digit', timeZone:'Asia/Ho_Chi_Minh'}) : '';
  const day = value => value ? new Date(value).toLocaleDateString('vi-VN', {day:'numeric', month:'long', year:'numeric'}) : '';
  const jumpToLatest = () => { const el = scrollContainerRef.current; if (el) el.scrollTop = el.scrollHeight; setNearLatest(true); };

  return <div className={`staff-chat-page chat-view-${mobileView}`}>
    <header className="sales-chat-heading"><h1 className="sr-only">Chat tư vấn</h1><p>Theo dõi khách hàng, làm rõ nhu cầu và chọn nhà phù hợp.</p><a className="sales-guide-link" href="/guides/sales-ai.html" target="_blank" rel="noopener noreferrer">Hướng dẫn dùng AI</a></header>
    <SaleIntake onCreated={conv=>{loadQueue(0);selectConversation(conv);}} onContinue={selectConversation} />
    {queueError && <div className="staff-alert staff-alert-error" role="alert">{queueError} <button className="staff-btn staff-btn-secondary" onClick={() => loadQueue()}>Tải lại danh sách</button></div>}
    {selectedId && <div className="sales-mobile-toolbar"><button type="button" className="staff-btn staff-btn-secondary" onClick={()=>setMobileView('inbox')}>Danh sách hội thoại</button><div role="group" aria-label="Không gian tư vấn"><button type="button" aria-pressed={mobileView==='conversation'} onClick={()=>setMobileView('conversation')}>Trao đổi</button><button type="button" aria-pressed={mobileView==='ai'} onClick={()=>setMobileView('ai')}>Hồ sơ & đề xuất</button></div></div>}
    <div className="staff-chat-layout">
      <section className="staff-chat-pane staff-queue-pane" aria-label="Danh sách hội thoại">
        <div className="sales-inbox-heading"><h2>Hội thoại</h2><span>{total} cuộc tư vấn</span></div>
        <div className="sales-inbox-tabs" role="group" aria-label="Lọc hội thoại">
          <button type="button" aria-pressed={queueTab==='assigned'} onClick={()=>{setQueueTab('assigned');setOffset(0);}}>Đang phụ trách</button>
          <button type="button" aria-pressed={queueTab==='unassigned'} onClick={()=>{setQueueTab('unassigned');setOffset(0);}}>Chờ tiếp nhận</button>
        </div>
        <div className="staff-chat-scroll sales-inbox-list">
          {loadingQueue && !conversations.length ? <p role="status">Đang tải hội thoại…</p> : !filteredQueue.length ? <p className="sales-empty">{queueTab==='assigned' ? 'Chưa có hội thoại được phân công.' : 'Không có yêu cầu chờ tiếp nhận.'}</p> : filteredQueue.map(item => <button key={item.id} type="button" className={`sales-inbox-item ${item.unread_count ? 'has-unread' : ''}`} aria-current={selectedId===item.id?'true':undefined} onClick={()=>selectConversation(item)}>
            <span className="sales-inbox-row"><span className="sales-inbox-status-dot" data-state={item.status} role="img" aria-label={item.status==='OPEN' ? 'Đang tư vấn' : 'Đã đóng'} title={item.status==='OPEN' ? 'Đang tư vấn' : 'Đã đóng'} /><strong title={item.customer_name || `#${item.id.substring(0,8)}`}>{item.customer_name || `#${item.id.substring(0,8)}`}</strong>{item.unread_count > 0 && <span className="chat-unread-badge" aria-label={`${item.unread_count} tin chưa đọc`}>{item.unread_count}</span>}</span>
            <span className="sales-inbox-preview">{item.assigned_sale ? `${item.latest_sender_role ? roleName(item.latest_sender_role)+': ' : ''}${item.latest_text || 'Chưa có tin nhắn'}` : 'Yêu cầu mới · Chờ phân công'}</span>
            <span className="sales-inbox-time"><time dateTime={item.latest_time || undefined} title="Tin nhắn cuối · Giờ Việt Nam">{inboxTime(item.latest_time)}<span>{inboxDate(item.latest_time)}</span></time></span>
          </button>)}
        </div>
        <div className="staff-queue-pagination"><span>Trang {Math.floor(offset/50)+1}</span><div><button type="button" className="staff-btn staff-btn-sm staff-btn-secondary" disabled={offset===0 || loadingQueue} onClick={()=>setOffset(Math.max(0,offset-50))}>Trước</button><button type="button" className="staff-btn staff-btn-sm staff-btn-secondary" disabled={nextOffset==null || loadingQueue} onClick={()=>setOffset(nextOffset)}>Tiếp</button></div></div>
      </section>
      <section className="staff-chat-pane staff-conversation-pane" aria-label="Trao đổi với khách">
        {!selectedId ? <div className="sales-conversation-empty"><h2>Bắt đầu từ một cuộc trò chuyện</h2><p>Chọn khách hàng trong danh sách. AI sẽ giúp bạn làm rõ nhu cầu và đối chiếu kho nhà.</p></div> : !selectedMeta?.assigned_sale ? <div className="sales-conversation-empty"><h2>Yêu cầu tư vấn #{selectedMeta.id.substring(0,8)}</h2><p>Tiếp nhận để xem tin nhắn và bắt đầu trao đổi với khách.</p>{errorMsg && <p role="alert">{errorMsg}</p>}<button type="button" disabled={claiming} className="staff-btn staff-btn-primary" onClick={handleClaim}>{claiming ? 'Đang tiếp nhận…' : 'Tiếp nhận yêu cầu'}</button></div> : <>
          <header className="sales-conversation-header"><div><h2>{selectedMeta.customer_name || `Khách hàng · #${selectedMeta.id.substring(0,8)}`}</h2><span className="sales-inbox-status" data-state={selectedMeta.status}>{selectedMeta.status==='OPEN' ? 'Đang tư vấn' : 'Đã đóng'}</span></div>{selectedMeta.status==='OPEN' && !confirmClose && <button type="button" disabled={closing || sendingMessage || loadingMessages} className="staff-btn staff-btn-secondary sales-close-button" onClick={()=>setConfirmClose(true)}>Đóng chat</button>}</header>
          {confirmClose && selectedMeta.status==='OPEN' && <div className="sales-close-confirm">
            <div><strong>Đóng cuộc trò chuyện này?</strong><p>Lịch sử được giữ lại. Khách và chuyên viên sẽ không thể gửi thêm tin nhắn trong cuộc trò chuyện này.</p></div>
            {selectedMeta.consultation_workflow && <div className="sales-close-fields">
              <label>Lý do đóng<select className="staff-input" value={closeReason} onChange={e=>setCloseReason(e.target.value)}><option value="MANUAL_CONTINUATION">Tiếp tục qua kênh thủ công</option><option value="WITHDRAWN">Khách rút nhu cầu</option><option value="UNREACHABLE">Chưa liên hệ được khách</option><option value="USEFUL_SHORTLIST">Đã có danh sách hữu ích</option><option value="NO_MATCH">Chưa có căn phù hợp</option></select></label>
              <div>
                <label htmlFor="sales-close-note">Ghi chú đóng (bắt buộc)</label>
                <textarea id="sales-close-note" className="staff-textarea" required minLength={10} maxLength={1000} aria-describedby="sales-close-note-help sales-close-note-status" aria-invalid={closeNote.length>0 && closeNote.trim().length<10} placeholder="Ví dụ: Tiếp tục tư vấn qua Zalo." value={closeNote} onChange={e=>setCloseNote(e.target.value)} />
                <p id="sales-close-note-help">Nhập từ 10 đến 1.000 ký tự, không tính khoảng trắng ở đầu và cuối.</p>
                <p id="sales-close-note-status" role="status">{closeNote.trim().length<10 ? `Cần thêm ${10-closeNote.trim().length} ký tự để xác nhận đóng.` : 'Ghi chú đã đủ độ dài để xác nhận đóng.'}</p>
              </div>
            </div>}
            <div><button type="button" disabled={closing} className="staff-btn staff-btn-secondary" onClick={()=>setConfirmClose(false)}>Hủy</button><button type="button" disabled={closing || sendingMessage || (selectedMeta.consultation_workflow && closeNote.trim().length<10)} className="staff-btn staff-btn-primary" onClick={handleClose}>{closing ? 'Đang đóng…' : 'Xác nhận đóng'}</button></div>
          </div>}
          {errorMsg && <div className="staff-alert staff-alert-error" role="alert">{errorMsg}</div>}
          <div ref={scrollContainerRef} className="staff-chat-scroll sales-transcript" onScroll={e=>{const el=e.currentTarget;setNearLatest(el.scrollHeight-el.scrollTop-el.clientHeight<48);}}>
            {nextBeforeSeq!==null && <button type="button" className="staff-btn staff-btn-sm staff-btn-secondary sales-load-older" disabled={loadingOlder} onClick={loadOlderMessages}>{loadingOlder ? 'Đang tải tin nhắn cũ…' : 'Tải tin nhắn cũ'}</button>}
            {loadingMessages ? <p role="status">Đang tải cuộc trò chuyện…</p> : !messages.length ? <p className="sales-empty">Chưa có tin nhắn nào.</p> : messages.map((m,index)=>{
              const payload = m.payload || {};
              const isSystem = m.sender_role==='SYSTEM' || m.kind==='CRITERIA_CONFIRMED';
              const dateChanged = m.created_at && day(m.created_at)!==day(messages[index-1]?.created_at);
              return <React.Fragment key={m.id || m.seq}>
                {dateChanged && <div className="sales-day-separator">{day(m.created_at)}</div>}
                {m.kind==='CRITERIA_PROPOSAL' && payload.profile ? <div className="sales-structured-message"><CriteriaCard profile={payload.profile} confirmed={messages.some(x=>x.kind==='CRITERIA_CONFIRMED' && x.payload?.proposal_id===payload.proposal_id)} isCustomer={false} current={payload.status!=='SUPERSEDED'} version={payload.version} /></div> : m.kind==='RECOMMENDATION' ? <section className="sales-proposal" aria-label="Đề xuất nhà đã gửi"><div className="sales-proposal-header"><h3>{payload.items?.length || 0} nhà được đề xuất</h3><span className={`sales-publication-status ${payload.status==='CURRENT'?'':'is-historical'}`}>{({CURRENT:'Đang hiệu lực',SUPERSEDED:'Đã thay thế',WITHDRAWN:'Đã thu hồi',INVALIDATED:'Không còn hiệu lực'})[payload.status] || 'Lưu trong lịch sử'}</span></div><p>{m.text}</p>{(payload.items || []).map(item=><Recommendation key={item.unit_id} item={item} current={payload.status==='CURRENT'} />)}<time dateTime={m.created_at}>{roleName(m.sender_role)} · {time(m.created_at)}</time></section> : <div className={`sales-message ${isSystem?'is-system':m.sender_role==='CUSTOMER'?'is-customer':m.sender_role==='ASSISTANT'?'is-assistant':'is-sale'}`}>
                  <div className="sales-message-meta">{m.sender_name || roleName(m.sender_role)}<time dateTime={m.created_at}>{time(m.created_at)}</time></div><div className="sales-message-text">{m.content || m.text || (m.kind==='CRITERIA_CONFIRMED'?'Khách đã xác nhận nhu cầu.':'Thông báo mới')}</div>
                </div>}
              </React.Fragment>;
            })}
            <div ref={messagesEndRef} />
          </div>
          <p className="sales-chat-announcement" role="status" aria-live="polite">{!nearLatest && latestId ? 'Có tin nhắn bên dưới. Chọn Tin mới nhất để xem.' : ''}</p>
          {!nearLatest && <button type="button" className="staff-btn staff-btn-secondary sales-jump" onClick={jumpToLatest}>Tin mới nhất</button>}
          {selectedMeta.status==='OPEN' ? <form onSubmit={handleSendMessage} className="sales-composer"><label className="sales-chat-announcement" htmlFor="sales-message">Tin nhắn cho khách hàng</label><textarea id="sales-message" className="staff-textarea" placeholder="Nhập phản hồi cho khách hàng…" rows={2} value={composerText} maxLength={5000} onChange={e=>{setComposerText(e.target.value);setClientMessageId('');}} disabled={sendingMessage || closing} onKeyDown={e=>{if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing){e.preventDefault();handleSendMessage(e);}}} /><button type="submit" className="staff-btn staff-btn-primary" disabled={sendingMessage || closing || !composerText.trim()}>{sendingMessage ? 'Đang gửi…' : 'Gửi'}</button><span className="sales-composer-hint">Enter để gửi · Shift + Enter xuống dòng</span></form> : <p className="sales-closed-notice" role="status">Đã đóng · Lịch sử trò chuyện được giữ lại.</p>}
        </>}
      </section>
      <section className="staff-chat-pane staff-ai-pane" aria-label="Hồ sơ và đề xuất riêng tư"><header className="sales-ai-header"><h2>Hồ sơ & đề xuất</h2><p>Chỉ chuyên viên thấy · Bạn duyệt trước khi gửi</p></header><div className="staff-chat-scroll staff-ai-content">
        {selectedMeta?.assigned_sale && <ConsultationWorkflow key={selectedId} conversationId={selectedId} draftStore={workflowDrafts.current} draftScope={JSON.stringify([user.id,user.membership_id || "legacy"])} onChanged={async()=>{
          const id=selectedId;
          try {
            const [meta,transcript]=await Promise.all([api(`/conversations/${id}`,'GET',undefined,undefined,'SALE'),api(`/conversations/${id}/messages`,'GET',undefined,undefined,'SALE')]);
            if(selectedRef.current!==id)return;
            setSelectedMeta(meta);setMessages(transcript.messages || []);setNextBeforeSeq(transcript.next_before_seq ?? null);loadQueue();
          }catch(error){if(selectedRef.current===id)setErrorMsg(error.message);}
        }} />}
        {selectedMeta?.status==='CLOSED' ? <p className="staff-ai-empty">Cuộc trò chuyện đã đóng. Trợ lý AI đã dừng cho cuộc trò chuyện này.</p> : selectedMeta?.assigned_sale ? <>{ai.visibleSeq!==null && <CopilotCard showSearch={false} key={ai.latestSeq} advice={ai.advice[ai.visibleSeq]} answered={ai.answered} searching={ai.searching} onFind={()=>ai.find()} onUseSuggestion={q=>{setComposerText(q);setClientMessageId('');setMobileView('conversation');}} />}<SaleAiPanel ai={ai} conversationId={selectedId} conversationMeta={selectedMeta} /></> : <p className="staff-ai-empty">Tiếp nhận một hội thoại để AI hỗ trợ phân tích nhu cầu.</p>}
      </div></section>
    </div>
  </div>;
}
