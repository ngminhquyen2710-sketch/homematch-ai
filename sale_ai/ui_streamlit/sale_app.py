"""
Giao dien Streamlit — vai SALE.
Chay: streamlit run ui_streamlit/sale_app.py --server.port 8502
(Backend FastAPI phai dang chay o port 8000 truoc)
"""

import sys
from pathlib import Path

import requests
import streamlit as st
from streamlit_autorefresh import st_autorefresh

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import get_settings  # noqa: E402

BACKEND = get_settings().backend_base_url

st.set_page_config(page_title="HomeMatch — Sale", page_icon="💼", layout="wide")
st.title("💼 HomeMatch — vai Sale")
st.caption(f"Mở song song `streamlit run ui_streamlit/customer_app.py` để đóng vai Khách. Backend: {BACKEND}")

st_autorefresh(interval=1500, key="sale_refresh")

chat_col, panel_col = st.columns([1, 1])


def render_copilot(index: int, a: dict, is_latest: bool) -> None:
    """Goi y cua AI Copilot ngay duoi tin nhan cua khach (chi Sale thay)."""
    if a.get("status") == "pending":
        st.caption("🤖 AI đang phân tích câu trả lời của khách...")
        return
    if a.get("status") == "error":
        st.caption(f"🤖 AI lỗi khi phân tích: {a.get('error')}")
        return
    with st.expander("🤖 AI gợi ý cho Sale" + ("" if is_latest else " (trước đó)"), expanded=is_latest):
        if a.get("note"):
            st.caption(a["note"])
        for w in a.get("warnings", []):
            st.warning(w, icon="⚠️")
        if a.get("missing_info"):
            st.markdown("**Còn thiếu:** " + " · ".join(a["missing_info"]))
        if a.get("suggested_questions"):
            st.markdown("**Câu có thể nhắn tiếp** (bấm biểu tượng copy rồi dán vào ô chat):")
            for q in a["suggested_questions"]:
                st.code(q, language=None, wrap_lines=True)
        f = a.get("feasibility") or {}
        crit = a.get("criteria") or {}
        if crit.get("budget_max") is not None or crit.get("bedrooms_min") is not None:
            if f.get("matches"):
                st.caption(f"📦 Kho hiện có {f['matches']} căn đạt điều kiện bắt buộc — rẻ nhất: {f.get('summary', '')}")
            else:
                st.caption("📦 Kho hiện không có căn nào đạt đủ điều kiện bắt buộc.")
                for o in f.get("relax_options", []):
                    st.caption(f"• {o}")
        if a.get("llm_error"):
            st.caption(f"LLM lỗi, đang dùng gợi ý rule-based: {a['llm_error']}")
        if is_latest and a.get("ready_to_search"):
            if st.button("🔍 Tìm phòng", key=f"copilot_find_{index}", type="primary", use_container_width=True):
                st.session_state["do_find"] = True


with chat_col:
    st.subheader("Hội thoại với khách")
    if st.button("🗑 Xoá hội thoại"):
        requests.post(f"{BACKEND}/api/reset")
        st.rerun()

    try:
        messages = requests.get(f"{BACKEND}/api/messages", timeout=5).json()["messages"]
        advice = requests.get(f"{BACKEND}/api/copilot", timeout=5).json()["advice"]
    except Exception as exc:
        st.error(f"Không kết nối được backend tại {BACKEND}. ({type(exc).__name__})")
        st.stop()

    chat_box = st.container(height=420)
    with chat_box:
        latest = max((int(k) for k in advice), default=-1)
        for i, m in enumerate(messages):
            role = "assistant" if m["role"] == "customer" else "user"
            avatar = "🧑" if m["role"] == "customer" else "💼"
            with st.chat_message(role, avatar=avatar):
                st.write(m["text"])
            if str(i) in advice:
                render_copilot(i, advice[str(i)], i == latest)

    text = st.chat_input("Nhập tin nhắn của sale...")
    if text:
        requests.post(f"{BACKEND}/api/messages", json={"role": "sale", "text": text})
        st.rerun()

with panel_col:
    st.subheader("AI tìm căn hộ phù hợp")
    find_clicked = st.button("Tìm ngay (bỏ qua gợi ý AI)", use_container_width=True)

    if find_clicked or st.session_state.pop("do_find", False):
        if not messages:
            st.warning("Chưa có hội thoại nào để trích xuất.")
        else:
            with st.spinner("Đang trích xuất tiêu chí và tìm căn hộ..."):
                resp = requests.post(f"{BACKEND}/api/find_properties", timeout=60).json()
            st.session_state["ticket"] = resp

    ticket = st.session_state.get("ticket")
    if not ticket:
        st.info("Trò chuyện ở cột bên trái. Sau mỗi câu trả lời của khách, AI sẽ gợi ý câu hỏi tiếp theo ngay dưới "
                "tin nhắn đó; khi đủ thông tin, bấm 🔍 Tìm phòng trong gợi ý.")
    elif ticket.get("error"):
        st.error(ticket["error"])
    else:
        mode = ticket.get("mode")
        if mode == "llm":
            st.success(f"🤖 LLM tool calling ({ticket.get('model', '?')}): tự gọi search_properties rồi giải thích dựa trên kết quả")
        else:
            st.warning("⚙ Đang chạy chế độ rule-based (chưa có API key cho LLM_PROVIDER, hoặc LLM lỗi)")
        if ticket.get("llm_error"):
            st.caption(f"⚠ Lỗi gọi LLM, đã tự động fallback: {ticket['llm_error']}")

        st.markdown("**Tiêu chí AI trích xuất:**")
        c = ticket["criteria"]
        cc1, cc2 = st.columns(2)
        budget_txt = f"{c['budget_max']/1_000_000_000:.2f} tỷ" if c.get("budget_max") else "Chưa rõ"
        cc1.metric("Ngân sách tối đa", budget_txt)
        cc2.metric("Số phòng ngủ", c.get("bedrooms_min") or "Chưa rõ")
        st.write("Khu vực:", ", ".join(c.get("districts", [])) or "Chưa rõ", "(bắt buộc)" if c.get("districts_hard") else "(ưu tiên)")
        st.write("Tiện ích:", ", ".join(c.get("amenities", [])) or "Chưa rõ", "(bắt buộc)" if c.get("amenities_hard") else "(ưu tiên)")
        def hard_txt(hard):
            return "(bắt buộc)" if hard else "(ưu tiên)"

        if c.get("floor_min") is not None or c.get("floor_max") is not None:
            lo, hi = c.get("floor_min"), c.get("floor_max")
            rng = f"tầng {lo}–{hi}" if lo is not None and hi is not None else (f"từ tầng {lo}" if lo is not None else f"đến tầng {hi}")
            st.write("Tầng:", rng, hard_txt(c.get("floor_hard")))
        if c.get("directions"):
            st.write("Hướng:", ", ".join(c["directions"]), hard_txt(c.get("directions_hard")))
        if c.get("area_min") is not None:
            st.write("Diện tích:", f"từ {c['area_min']:g} m²", hard_txt(c.get("area_hard")))
        if ticket.get("semantic_query"):
            st.write("Nhu cầu mô tả (tìm theo ngữ nghĩa):", ticket["semantic_query"])
        if c.get("unclear"):
            st.warning("⚠ " + " · ".join(c["unclear"]))
        r = ticket.get("retrieval")
        if r:
            if r.get("semantic_used"):
                st.caption(f"🔎 Xếp hạng kết hợp điểm ưu tiên + độ tương đồng mô tả ({r.get('embedding_model')})")
            else:
                st.caption("🔎 Chỉ xếp hạng theo điểm ưu tiên" + (f" — {r['semantic_error']}" if r.get("semantic_error") else ""))

        if ticket.get("explanation"):
            st.markdown("**Tóm tắt cho Sale:**")
            st.info(ticket["explanation"])

        st.markdown("---")
        if ticket.get("no_match"):
            st.error(ticket.get("message"))
            st.caption(f"Đã kiểm tra {ticket.get('checked_count')} căn trong kho.")
        else:
            recs = ticket.get("recommendations", [])
            st.markdown(f"**Đề xuất ({len(recs)} căn, đã lọc từ {ticket.get('checked_count')} căn):**")
            for item in recs:
                apt = item["apartment"]
                with st.expander(f"{apt['project']} — {apt['district']} — {apt['price']/1_000_000_000:.2f} tỷ", expanded=True):
                    st.write(f"{apt['bedrooms']} PN · {apt['area_m2']} m² · Tầng {apt['floor']} · Hướng {apt['direction']} · Mã {apt['id']}")
                    if apt.get("description"):
                        sim = f" · độ phù hợp mô tả {item['similarity'] * 100:.0f}%" if item.get("similarity") is not None else ""
                        st.caption(f"📝 {apt['description']} _(mô tả chưa xác minh{sim})_")
                    if item.get("matched"):
                        st.markdown("✅ **Đáp ứng:** " + "; ".join(item["matched"]))
                    if item.get("tradeoffs"):
                        st.markdown("⚖ **Đánh đổi:** " + "; ".join(item["tradeoffs"]))
                    if item.get("unverified"):
                        st.markdown("❓ **Chưa xác minh:** " + "; ".join(item["unverified"]))
