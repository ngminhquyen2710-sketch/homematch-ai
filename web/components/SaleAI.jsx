"use client";
// Sale AI (thu muc sale_ai/) trong trang /staff/chat — chuyen nguyen tu sale.html cua ban demo:
//   - CopilotCard: goi y chen trong luong chat sau tin moi nhat cua khach, an khi Sale da nhan tiep
//   - SaleAiPanel: ho so nhu cau + ket qua tim (3 phan khuc khi thieu thong tin) + tom tat thu gon
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api, formatBillion } from "../lib/api";
import AiFeedback from './AiFeedback';
import { useStaff } from './StaffShell';
import { salesAiError } from '../lib/sales-ai-status';
import MatchAssessment from './MatchAssessment';

const POLL_MS = 1500;

const post = (path, body) => api('/sale-ai' + path, 'POST', body, undefined, undefined, { timeoutMs: 120000 });

// tin nhan cua P-108 -> dang ban demo dung (chi tin van ban cua khach / sale)
export function toAiMessages(messages) {
  return messages
    .filter((m) => (m.kind || "TEXT") === "TEXT" && (m.sender_role === "CUSTOMER" || m.sender_role === "SALE"))
    .map((m) => ({ seq: m.seq, role: m.sender_role === "CUSTOMER" ? "customer" : "sale", text: m.content || m.text || "" }))
    .filter((m) => m.text.trim());
}

export function useSaleAi(conversationId, messages) {
  const { user } = useStaff();
  const tenantMode = !!user?.membership_id;
  const [advice, setAdvice] = useState({});
  const [result, setResult] = useState(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState(null);
  const [quota, setQuota] = useState(null);
  const [availability, setAvailability] = useState(null);
  const aiMessages = toAiMessages(messages);
  const key = JSON.stringify(aiMessages.filter(m => m.role === 'customer').map(m => m.seq));
  const latestRef = useRef(aiMessages);
  const activeConversation = useRef(conversationId); activeConversation.current = conversationId;
  const searchLock = useRef(false);
  latestRef.current = aiMessages;
  useEffect(() => {
    activeConversation.current = conversationId;
    return () => { if (activeConversation.current === conversationId) activeConversation.current = null; };
  }, [conversationId]);

  useEffect(() => {
    searchLock.current = false; setSearching(false);
    setAdvice({});
    setResult(null);
    setError(null);
  }, [conversationId]);

  useEffect(() => {
    if (!tenantMode || !conversationId) return;
    let active = true;
    setAvailability(null);
    const load = () => api('/sale-ai/availability').then(data => {
      if (active) { setAvailability(data); setError(data.blocking_reason ? salesAiError(new Error(data.blocking_reason)) : null); }
    }).catch(e => { if (active) { setAvailability({mode:'OFF',available:false}); setError(salesAiError(e)); } });
    load();
    const timer = setInterval(load, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [tenantMode, conversationId]);

  // hoi Copilot moi khi co tin moi; lap lai trong luc con goi y "dang phan tich"
  useEffect(() => {
    if (!conversationId || !user) return;
    if (tenantMode && (!availability || availability.mode !== 'LIVE' || availability.available === false)) return;
    const lastCustomer = [...aiMessages].reverse().find(m => m.role === 'customer');
    if (!lastCustomer || /^(ok|okay|thanks|thank you|cảm ơn|cám ơn|dạ|vâng|ừ|được)[.!\s]*$/i.test(lastCustomer.text.trim())) return;
    let stopped = false;
    let timer;
    const tick = async () => {
      try {
        const data = await post("/copilot", { conversation_id: conversationId });
        if (stopped) return;
        setAdvice(data.advice || {});
        if (data.quota) setQuota(data.quota);
        setError(null);
        if (Object.values(data.advice || {}).some((a) => a.status === "pending")) timer = setTimeout(tick, POLL_MS);
      } catch (e) {
        if (!stopped) setError(salesAiError(e));
      }
    };
    timer = setTimeout(tick, 900);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [conversationId, key, tenantMode, user?.id, availability?.mode, availability?.available]);

  const analyze = useCallback(async () => {
    if (searchLock.current || !conversationId) return;
    searchLock.current = true;
    const selected = conversationId;
    setSearching(true); setError(null);
    try {
      const started = Date.now();
      let data;
      do {
        data = await post('/assist', {conversation_id:selected});
        if (activeConversation.current !== selected) return;
        setAdvice(data.advice || {});
        if (!Object.values(data.advice || {}).some(a => a.status === 'pending')) break;
        await new Promise(resolve => setTimeout(resolve, POLL_MS));
      } while (Date.now() - started < 320000 && activeConversation.current === selected);
    } catch(e) { if (activeConversation.current === selected) setError(salesAiError(e)); }
    finally { if (activeConversation.current === selected) { searchLock.current = false; setSearching(false); } }
  }, [conversationId]);

  const find = useCallback(async () => {
    if (searchLock.current || !conversationId) return;
    searchLock.current = true; const selectedConversation = conversationId;
    setSearching(true);
    setResult({ loading: true });
    try {
      let data = await post("/find", { conversation_id: conversationId });
      const started = Date.now();
      while (data.loading && activeConversation.current === selectedConversation && Date.now() - started < 320000) {
        await new Promise(resolve => setTimeout(resolve, POLL_MS));
        data = await post('/find', { conversation_id: selectedConversation });
      }
      if (data.quota && activeConversation.current === selectedConversation) setQuota(data.quota);
      if (data.loading) data = { error: 'AI vẫn đang xử lý. Bạn có thể tiếp tục chat và kiểm tra lại sau.' };
      if (activeConversation.current === selectedConversation) setResult(data);
    } catch (e) {
      if (activeConversation.current === selectedConversation) setResult({ error: salesAiError(e) });
    } finally {
      if (activeConversation.current === selectedConversation) { searchLock.current = false; setSearching(false); }
    }
  }, [searching, conversationId, tenantMode]);

  // 0 can dat -> Sale bam 1 phuong an noi long: tim lai theo tieu chi da noi (chi loc DB, khong goi LLM),
  // giu ket qua goc trong relaxedFrom de quay lai duoc
  const findRelaxed = useCallback(async (option, original) => {
    if (searchLock.current || !conversationId) return;
    searchLock.current = true; const selectedConversation = conversationId;
    setSearching(true);
    setResult({ loading: true });
    try {
      const data = await post("/find_relaxed", {
        conversation_id: conversationId,
        criteria: option.criteria, semantic_query: original.semantic_query || "", label: option.label,
        original_snapshot_id: original.search_snapshot_id,
      });
      if (activeConversation.current === selectedConversation) setResult(data.error ? { error: data.error } : { ...data, relaxedFrom: { label: option.label, original } });
    } catch (e) {
      if (activeConversation.current === selectedConversation) setResult({ error: salesAiError(e) });
    } finally {
      if (activeConversation.current === selectedConversation) { searchLock.current = false; setSearching(false); }
    }
  }, [searching, conversationId]);

  // goi y cho tin moi nhat cua khach — khi Sale da nhan tiep thi KHONG an nua (component tu thu
  // gon, xem CopilotCard), van giu de Sale mo lai bam "Tim phong" neu khach im lang.
  const seqs = Object.keys(advice).map(Number);
  const latestSeq = seqs.length ? Math.max(...seqs) : null;
  const answered = latestSeq !== null && aiMessages.some((m) => m.seq > latestSeq && m.role === "sale");
  const visibleSeq = latestSeq; // giu ten cu de tuong thich, gio luon = latestSeq (khong an theo answered nua)

  // ho so = goi y moi nhat da phan tich xong
  const doneSeqs = seqs.filter((s) => advice[s].status === "done").sort((a, b) => b - a);
  const profile = doneSeqs.length ? advice[doneSeqs[0]] : null;
  const updating = doneSeqs.length > 0 && doneSeqs[0] !== latestSeq;

  return { advice, visibleSeq, latestSeq, answered, profile, updating, result, searching, find, findRelaxed, tenantMode,
    restoreResult: setResult, error, quota, analyze, availability };
}

function fmtPrice(v) {
  return formatBillion(v);
}

// answered = Sale da nhan tiep tin nhac cua khach nay chua. Truoc day, khi answered=true thi
// component nay bi an hoan toan — khien nut "Tim phong" cung mat theo, neu khach im lang la Sale
// het cach bam tim. Gio: tu THU GON (khong bien mat) khi Sale vua tra loi, bam lai de mo ra dung
// nguyen ven (van bam duoc goi y / Tim phong). Dung `key={latestSeq}` o noi goi de reset trang
// thai thu gon moi khi co tin nhan moi cua khach.
export function CopilotCard({ advice: a, answered, searching, onFind, onUseSuggestion, showSearch = true }) {
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => {
    if (answered) setCollapsed(true);
  }, [answered]);

  if (!a) return null;
  if (a.status === "pending") {
    return <div className="copilot pending">AI đang phân tích nhu cầu…</div>;
  }
  if (a.status === "error") {
    return <div className="copilot"><div className="cp-err">Chưa phân tích được nhu cầu: {a.error}</div></div>;
  }
  const warnings = a.warnings || [];
  const questions = a.suggested_questions || [];
  const f = a.feasibility;
  const c = a.criteria || {};
  const lacksBasics = c.budget_max == null || c.bedrooms_min == null;
  const label = a.ready_to_search ? "Tìm căn phù hợp"
    : lacksBasics ? "Tìm với thông tin hiện có (chưa đủ thông tin → 3 căn ở 3 phân khúc giá)"
    : "Tìm với thông tin hiện có (chưa đủ điều kiện)";

  if (collapsed) {
    return (
      <button type="button" className="copilot-collapsed" onClick={() => setCollapsed(false)}>
        <span>Gợi ý AI cho tin nhắn này</span>
        {warnings.length > 0 && <span className="cp-mini-badge">{warnings.length} cảnh báo</span>}
        <span className="copilot-collapsed-open">Xem lại ▸</span>
      </button>
    );
  }

  return (
    <div className="copilot">
      <div className="cp-head">
        <span>Gợi ý cho chuyên viên <span className="mode">· riêng tư</span></span>
        {answered && (
          <button type="button" className="cp-collapse-btn" onClick={() => setCollapsed(true)} title="Thu gọn">
            Thu gọn ▾
          </button>
        )}
      </div>
      {a.note && <div className="cp-note">{a.note}</div>}
      {a.referenced_units?.length > 0 && (
        <>
          <div className="cp-label">Khách hỏi đích danh</div>
          {a.referenced_units.map((u) => (
            <div key={u.id} className="cp-ref">
              <Link href={`/homes/${u.id}`} target="_blank" rel="noopener noreferrer" className="apt-link">
                {u.project} — {u.district}
              </Link>
              <div className="cp-ref-meta">
                Mã {u.id} · {u.bedrooms == null ? "chưa rõ PN" : `${u.bedrooms} PN`} · {Number(u.area_m2).toFixed(1)} m² · <b>{fmtPrice(u.price)}</b>
                {u.status !== "available" && <span className="cp-ref-status"> · {u.status === "sold" ? "đã bán" : u.status === "reserved" ? "đang giữ chỗ" : u.status}</span>}
              </div>
            </div>
          ))}
        </>
      )}
      {a.missing_unit_refs?.length > 0 && (
        <div className="cp-warn">
          ⚠ Khách hỏi mã căn {a.missing_unit_refs.join(", ")} nhưng không có trong kho đang bán (có thể đã ẩn/bán hoặc gõ sai mã).
        </div>
      )}
      {warnings.map((w, i) => <div key={i} className="cp-warn">⚠ {w}</div>)}
      {a.missing_info?.length > 0 && (
        <>
          <div className="cp-label">Còn thiếu</div>
          <div>{a.missing_info.map((x, i) => <span key={i} className="chip">{x}</span>)}</div>
        </>
      )}
      {a.declined_info?.length > 0 && (
        <>
          <div className="cp-label">Khách không muốn cung cấp (không hỏi lại)</div>
          <div>{a.declined_info.map((x, i) => <span key={i} className="chip declined">{x}</span>)}</div>
        </>
      )}
      {questions.length > 0 && (
        <>
          <div className="cp-label">Câu có thể nhắn tiếp (bấm để điền)</div>
          {questions.map((q, i) => (
            <button key={i} type="button" className="cp-q" onClick={() => onUseSuggestion(q)}>{q}</button>
          ))}
        </>
      )}
      {/* kiem tra kho: so lieu that tu bo loc cung cua retriever, khong phai LLM doan */}
      {f && (c.budget_max != null || c.bedrooms_min != null) && (
        f.matches > 0 ? (
          <div className="cp-stock">📦 Kho hiện có <b>{f.matches}</b> căn đạt các điều kiện bắt buộc{f.summary ? ` — rẻ nhất: ${f.summary}` : ""}.</div>
        ) : (
          <div className="cp-stock bad">
            📦 Kho hiện <b>không có căn nào</b> đạt đủ điều kiện bắt buộc.
            {f.relax_options?.length > 0 && <ul>{f.relax_options.map((o, i) => <li key={i}>{o}</li>)}</ul>}
          </div>
        )
      )}
      {/* nut tim luon hien: khach co the khong muon chia se them -> van tim duoc */}
      {showSearch && <button type="button" className={`cp-find ${a.ready_to_search ? "" : "soft"}`} disabled={searching} onClick={onFind}>
        {searching ? "Đang tìm..." : label}
      </button>}
      {a.llm_error && <div className="cp-err">AI chưa khả dụng. Đang đối chiếu theo dữ liệu cấu trúc.</div>}
    </div>
  );
}

function Tags({ items, hard }) {
  return items.map((x, i) => <span key={i} className={`tag ${hard ? "hard" : ""}`}>{x}</span>);
}

// Hien 1 truong tieu chi voi 3 trang thai: co gia tri -> hien gia tri; khach chua tung nhac toi ->
// de trong (khong ghi gi); khach da tra loi kieu "khong biet"/"khong the cung cap" -> ghi "Chưa rõ".
function fieldValue(value, topic, declinedTopics) {
  if (value) return value;
  return declinedTopics?.includes(topic) ? "Chưa rõ" : "";
}

function Criteria({ c, semanticQuery, title, declinedTopics }) {
  const hardLabel = (hard) => (hard ? "(bắt buộc)" : "(ưu tiên)");
  const floor = c.floor_min != null && c.floor_max != null ? `tầng ${c.floor_min}–${c.floor_max}`
    : c.floor_min != null ? `từ tầng ${c.floor_min}` : `đến tầng ${c.floor_max}`;
  return (
    <>
      {title && <div className="section-title">{title}</div>}
      <div className="criteria-grid">
        <div className="item"><b>Ngân sách tối đa:</b><br />{fieldValue(c.budget_max ? fmtPrice(c.budget_max) : "", "budget", declinedTopics)}</div>
        <div className="item"><b>Số phòng ngủ:</b><br />{fieldValue(c.bedrooms_min ? `${c.bedrooms_min} ${hardLabel(c.bedrooms_hard)}` : "", "bedrooms", declinedTopics)}</div>
        <div className="item"><b>Khu vực:</b><br />{c.districts?.length ? <Tags items={c.districts} hard={c.districts_hard} /> : fieldValue("", "district", declinedTopics)}</div>
        <div className="item"><b>Tiện ích ưu tiên:</b><br />{c.amenities?.length ? <Tags items={c.amenities} hard={c.amenities_hard} /> : ""}</div>
        {(c.floor_min != null || c.floor_max != null) && <div className="item"><b>Tầng:</b><br />{floor} {hardLabel(c.floor_hard)}</div>}
        {c.directions?.length > 0 && <div className="item"><b>Hướng:</b><br /><Tags items={c.directions} hard={c.directions_hard} /></div>}
        {c.area_min != null && <div className="item"><b>Diện tích:</b><br />từ {Number(c.area_min).toFixed(1)} m² {hardLabel(c.area_hard)}</div>}
        {semanticQuery && <div className="item wide"><b>Nhu cầu mô tả (tìm theo ngữ nghĩa):</b><br />{semanticQuery}</div>}
      </div>
      {c.unclear?.length > 0 && <div className="unclear-list">⚠ {c.unclear.join(" · ")}</div>}
    </>
  );
}

// unverified_info lan ca ghi chu ve NGUON du lieu ("...theo nguồn; chưa xác minh độc lập", "nội dung mô
// tả...") — do khong phai nhuoc diem cua can (gia/dien tich/so phong van hien day du o tren), chi giu
// nhuoc diem cu the nhu "tiếng ồn"
const isSourceNote = (u) => /xác minh|kiểm chứng|theo nguồn|nội dung mô tả/i.test(u);

function Apartment({ item, selectable, checked, onToggle }) {
  const apt = item.apartment;
  const block = (title, rows, cls) => rows?.length > 0 && (
    <div className="apt-block">
      <div className="apt-block-title">{title}</div>
      <ul>{rows.map((r, i) => <li key={i} className={cls}>{r}</li>)}</ul>
    </div>
  );
  const cons = [
    ...(item.tradeoffs || []),
    ...(item.unverified || []).filter((u) => !isSourceNote(u)),
  ];
  return (
    <div className={`apt-card ${selectable ? "selectable" : ""}`}>
      {selectable && (
        <label className="apt-select">
          <input type="checkbox" checked={checked} onChange={() => onToggle(apt.id)} />
          Chọn gửi cho khách
        </label>
      )}
      {item.segment && <div className="apt-segment">{item.segment}</div>}
      <h4>
        <Link href={`/homes/${apt.id}`} target="_blank" rel="noopener noreferrer" className="apt-link">
          {apt.title || apt.project || "Bất động sản được đề xuất"}
        </Link>
      </h4>
      <div className="apt-meta">{apt.property_type === "HOUSE" ? "Nhà riêng" : "Căn hộ"} · {apt.bedrooms == null ? "Chưa rõ phòng ngủ" : `${apt.bedrooms} PN`} · {Number(apt.area_m2).toFixed(1)} m² · {apt.property_type === "HOUSE" ? `${apt.storeys ?? "Chưa rõ"} tầng nhà` : `Tầng ${apt.floor ?? "chưa rõ"}`} · Hướng {apt.direction ?? "chưa rõ"}</div>
      <div className="apt-price">{fmtPrice(apt.price)}</div>
      {/* ly do chon can: bat buoc co (dac biet voi can gan nhat khi kho khong co can dat het dieu kien) */}
      {item.fit_reason && <div className="apt-fit-reason"><b>Lý do đề xuất:</b> {item.fit_reason}</div>}
      <MatchAssessment assessment={item.match_assessment} />
      {apt.description && (
        <div className="apt-desc">
          {/* y chinh do AI tom tat (bo lien he/hashtag/"***" cua tin dang); mo ta goc thu gon ben duoi */}
              <details className="apt-raw">
                <summary>Xem mô tả gốc</summary>
                {apt.description}
                <p className="note">Mô tả từ tin đăng · chưa xác minh</p>
              </details>
        </div>
      )}
      {!item.match_assessment && block("Điểm phù hợp", item.matched, "match")}
      {!item.match_assessment && block("Điểm cần cân nhắc", cons, "tradeoff")}
    </div>
  );
}

// cac truong hien trong bang tieu chi — dung de biet tieu chi tim co khac ho so nhu cau khong
const SHOWN_FIELDS = ["budget_max", "bedrooms_min", "bedrooms_hard", "districts", "districts_hard", "amenities",
  "amenities_hard", "floor_min", "floor_max", "floor_hard", "directions", "directions_hard", "area_min", "area_hard"];

function sameCriteria(a, b) {
  if (!a || !b) return false;
  return SHOWN_FIELDS.every((k) => JSON.stringify(a[k] ?? null) === JSON.stringify(b[k] ?? null));
}

// Danh sach can de xuat + chon can gui cho khach (checkbox tren tung the + "chon tat ca"/"bo chon"),
// dung chung 1 state selection giua the Apartment (checkbox) va thanh gui o duoi.
function SendToCustomerGroup({ recommendations, conversationId, diversified, snapshotId, canSend }) {
  const ids = recommendations.map((item) => item.apartment.id);
  const idsKey = ids.join(",");
  const [selected, setSelected] = useState(() => new Set(ids));
  const [sending, setSending] = useState(false);
  const [sentAt, setSentAt] = useState(null);
  const [err, setErr] = useState(null);
  const sendLock = useRef(false);
  const requestKeys = useRef(new Map());
  const activeTarget = useRef(conversationId); activeTarget.current=conversationId;

  // moi lan ket qua tim thay doi (tim moi), mac dinh chon lai tat ca can vua tra ve
  useEffect(() => { setSelected(new Set(ids)); setSentAt(null); setErr(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idsKey,conversationId]);

  const toggle = (id) => setSelected((prev) => {
    const next = new Set(prev);
    next.has(id) ? next.delete(id) : next.add(id);
    return next;
  });
  const selectAll = () => setSelected(new Set(ids));
  const selectNone = () => setSelected(new Set());

  const send = async () => {
    if (sendLock.current || selected.size === 0 || !canSend) return;
    sendLock.current=true;const selectedConversation=conversationId;
    setSending(true);
    setErr(null);
    try {
      const unit_ids = ids.filter((id) => selected.has(id));
      const intro = unit_ids.length === 1
        ? "Dạ em gửi anh/chị 1 căn phù hợp ạ, anh/chị xem thử nhé!"
        : `Dạ em gửi anh/chị ${unit_ids.length} căn phù hợp nhất ạ, anh/chị xem thử nhé!`;
      const identity=JSON.stringify([conversationId,unit_ids,intro,snapshotId]);
      if(!requestKeys.current.has(identity))requestKeys.current.set(identity,crypto.randomUUID());
      await api(`/conversations/${conversationId}/send-properties`, "POST", {
        unit_ids, introduction: intro, idempotency_key: requestKeys.current.get(identity),
        search_snapshot_id: snapshotId,
      });
      if(activeTarget.current===selectedConversation)setSentAt(Date.now());
    } catch (e) {
      if(activeTarget.current===selectedConversation)setErr(e.message || "Không gửi được cho khách.");
    } finally {
      sendLock.current=false;if(activeTarget.current===selectedConversation)setSending(false);
    }
  };

  return (
    <>
      {diversified && (
        <div className="unclear-list">⚠ Khách chưa cho đủ ngân sách / số phòng ngủ → chọn 3 căn ở 3 phân khúc giá khác nhau để thăm dò.</div>
      )}
      {conversationId && (
        <div className="send-bar">
          <div className="send-bar-row">
            <button type="button" className="send-link" onClick={selectAll}>Chọn tất cả</button>
            <button type="button" className="send-link" onClick={selectNone}>Bỏ chọn</button>
            <span className="send-count">{selected.size}/{ids.length} căn được chọn</span>
          </div>
          <button type="button" className="cp-find" disabled={sending || selected.size === 0 || !canSend} onClick={send}>
            {sending ? "Đang gửi..." : `📤 Gửi ${selected.size || ""} căn cho khách`}
          </button>
          {sentAt && <div className="send-ok">✓ Đã gửi cho khách, khách sẽ thấy ngay trong khung chat.</div>}
          {err && <div className="cp-err">{err}</div>}
        </div>
      )}
      {recommendations.map((item) => (
        <Apartment key={item.apartment.id} item={item} selectable={!!conversationId}
          checked={selected.has(item.apartment.id)} onToggle={toggle} />
      ))}
    </>
  );
}

// 0 can dat: cac phuong an noi long TUNG dieu kien ma kho con can that (so lieu tu DB, khong phai LLM doan)
function RelaxOptions({ options, disabled, onPick }) {
  if (!options?.length) {
    return <div className="relax-empty">Kho hiện không có phương án gần nào — kể cả khi nới từng điều kiện một.</div>;
  }
  return (
    <div className="relax-list">
      <div className="relax-title">Phương án nới lỏng (đã kiểm tra có căn thật trong kho)</div>
      {options.map((o) => (
        <div key={o.label} className="relax-opt">
          <div className="relax-label">{o.label}</div>
          <div className="relax-summary">{o.summary}</div>
          <button type="button" className="relax-btn" disabled={disabled} onClick={() => onPick(o)}>
            Xem {o.count} căn ▸
          </button>
        </div>
      ))}
    </div>
  );
}

function Result({ data, profile, conversationId, searching, onRelax, onBack, canSend }) {
  if (data.loading) return <div className="empty-hint">🔍 Đang trích xuất tiêu chí và tìm căn hộ...</div>;
  if (data.error) return <div className="no-match">{data.error}</div>;
  const r = data.retrieval;
  // can khach hoi dich danh: ghim len dau, chon gui duoc nhu can de xuat; bo trung neu da nam trong de xuat
  const pinned = (data.referenced_units || []).map((item) => ({ ...item, segment: "📌 Khách hỏi đích danh" }));
  const pinnedIds = new Set(pinned.map((item) => item.apartment.id));
  const recs = (data.recommendations || []).filter((item) => !pinnedIds.has(item.apartment.id));
  return (
    <>
      {data.relaxedFrom && (
        <div className="relax-banner">
          <div>
            ⚠ Kết quả theo phương án nới lỏng: <b>{data.relaxedFrom.label}</b>. Khác yêu cầu gốc của khách —
            nên xác nhận với khách trước khi gửi căn.
          </div>
          <button type="button" className="send-link" onClick={() => onBack(data.relaxedFrom.original)}>
            ← Quay lại kết quả gốc
          </button>
        </div>
      )}
      <p className="match-caption">{data.mode === 'relaxed' ? 'Phương án đối chiếu sau khi nới lỏng tiêu chí.' : 'Kết quả đối chiếu kho nhà theo nhu cầu hiện có.'}</p>
      {/* khong lap lai bang da hien o "Ho so nhu cau": giong thi 1 dong, khac thi thu gon */}
      {sameCriteria(data.criteria, profile?.criteria) && (data.semantic_query || "") === (profile?.semantic_query || "") ? (
        <>
          <div className="criteria-same">✓ Tiêu chí dùng để tìm giống hồ sơ nhu cầu ở trên.</div>
          {data.criteria.unclear?.length > 0 && <div className="unclear-list">⚠ {data.criteria.unclear.join(" · ")}</div>}
        </>
      ) : (
        <details className="summary-box">
          <summary className="section-title">Tiêu chí dùng để tìm (khác hồ sơ hiện tại)</summary>
          <Criteria c={data.criteria} semanticQuery={data.semantic_query} title={null} />
        </details>
      )}
      {data.explanation && (
        // thu gon mac dinh, bam mui ten de xem day du
        <details className="summary-box">
          <summary className="section-title">Tóm tắt cho Sale</summary>
          <div className="item summary">{data.explanation.replace(/\*\*/g, "")}</div>
        </details>
      )}
      {data.missing_unit_refs?.length > 0 && (
        <div className="unclear-list">
          ⚠ Khách hỏi mã căn {data.missing_unit_refs.join(", ")} nhưng không có trong kho đang bán (có thể đã ẩn/bán hoặc gõ sai mã).
        </div>
      )}
      <div className="section-title">
        {data.no_match
          ? (pinned.length ? `Căn khách hỏi đích danh (${pinned.length}) · Kết quả theo tiêu chí` : "Kết quả")
          : `Đề xuất (${pinned.length ? `${pinned.length} căn khách hỏi + ` : ""}${recs.length} căn, đã lọc từ ${data.checked_count} căn)`}
      </div>
      {data.no_match ? (
        <>
          {pinned.length > 0 && <SendToCustomerGroup recommendations={pinned} conversationId={conversationId} snapshotId={data.search_snapshot_id} canSend={canSend} />}
          <div className="no-match">
            {data.message}<br /><br />Đã kiểm tra {data.checked_count} căn trong kho, không có căn nào đạt đủ điều kiện bắt buộc.
          </div>
          {recs.length > 0 && (
            <>
              <div className="section-title">AI đề xuất {recs.length} căn gần yêu cầu nhất (xếp theo % phù hợp)</div>
              <div className="unclear-list">⚠ Các căn dưới đây gần nhu cầu nhất nhưng chưa đáp ứng đầy đủ tiêu chí — xem phần “Chưa đạt / Gần đạt”. Chuyên viên có thể duyệt gửi kèm các điểm khác biệt.</div>
              <SendToCustomerGroup recommendations={recs} conversationId={conversationId} snapshotId={data.search_snapshot_id} canSend={canSend} />
            </>
          )}
          <RelaxOptions options={data.relax_options} disabled={searching} onPick={(o) => onRelax(o, data)} />
        </>
      ) : (
        <SendToCustomerGroup recommendations={[...pinned, ...recs]} conversationId={conversationId} diversified={data.diversified} snapshotId={data.search_snapshot_id} canSend={canSend} />
      )}
    </>
  );
}

export function SaleAiPanel({ ai, conversationId, conversationMeta }) {
  const { profile, updating, result, searching, find, findRelaxed, restoreResult, error } = ai;
  const requirementVersion = conversationMeta?.requirement_version;
  const resultRequirement = useRef({result:null, version:null});
  if (resultRequirement.current.result !== result) resultRequirement.current = {result, version:result?.requirement_version ?? requirementVersion};
  const needsRefresh = !!requirementVersion && resultRequirement.current.version !== requirementVersion;
  const canSend = !!result?.search_snapshot_id && !needsRefresh;
  return (
    <section className="sale-ai" aria-label="Hồ sơ và gợi ý AI">
      <div className="panel-head">
        <h2>Hồ sơ nhu cầu &amp; gợi ý</h2>
        {ai.availability?.mode === 'MANUAL' && <button type="button" className="find-now" disabled={searching || ai.availability?.available === false} onClick={ai.analyze}>Phân tích nhu cầu</button>}
        <button type="button" className="find-now" disabled={searching || (ai.tenantMode && (!ai.availability || ai.availability.available === false))} onClick={find} title="Phân tích nhu cầu nếu cần và tìm trong giỏ hàng">
          Tìm căn theo nhu cầu
        </button>
      </div>
      {error && <div className="no-match" role="alert" style={{ marginTop: 8 }}>{error}</div>}
      {profile && (
        <Criteria
          c={{ ...profile.criteria, unclear: [] }}
          semanticQuery={profile.semantic_query}
          declinedTopics={profile.declined_topics}
          title={<>Hồ sơ nhu cầu{updating && <span className="updating"> (đang cập nhật...)</span>}</>}
        />
      )}
      <div className="result">
        {result?.search_snapshot_id && needsRefresh && <div className="summary-box"><p role="status">Nhu cầu đã được xác nhận. Tìm lại để cập nhật kết quả trước khi gửi nhà.</p><button type="button" className="cp-find" disabled={searching} onClick={find}>Tìm lại theo nhu cầu đã xác nhận</button></div>}
        {result?._ai_trace_id && !result.loading && <AiFeedback conversationId={conversationId} traceId={result._ai_trace_id} />}
        {profile?._ai_trace_id && <AiFeedback conversationId={conversationId} traceId={profile._ai_trace_id} />}
        {result ? (
          <Result data={result} profile={profile} conversationId={conversationId} searching={searching} canSend={canSend}
            onRelax={findRelaxed} onBack={restoreResult} />
        ) : (
          <div className="empty-hint">
            {ai.availability?.mode === 'OFF' ? 'Hỗ trợ AI đang tắt. Tiếp tục trao đổi và tìm nhà bằng bộ lọc thủ công.' : ai.availability?.mode === 'MANUAL' ? 'AI chỉ chạy khi bạn chọn Phân tích nhu cầu hoặc Tìm căn theo nhu cầu.' : <>Trao đổi với khách để làm rõ nhu cầu. AI gợi ý câu hỏi trong không gian riêng tư; khi sẵn sàng, chọn <b>Tìm căn theo nhu cầu</b>.</>}
          </div>
        )}
      </div>
    </section>
  );
}
