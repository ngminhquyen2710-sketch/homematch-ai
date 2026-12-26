"""
Giao dien Streamlit — vai KHACH HANG.
Chay: streamlit run ui_streamlit/customer_app.py --server.port 8501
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

st.set_page_config(page_title="HomeMatch — Khách hàng", page_icon="🏠")
st.title("🏠 HomeMatch — vai Khách hàng")
st.caption(f"Mở song song `streamlit run ui_streamlit/sale_app.py` để đóng vai Sale. Backend: {BACKEND}")

st_autorefresh(interval=1500, key="customer_refresh")

col1, col2 = st.columns([4, 1])
with col2:
    if st.button("🗑 Xoá hội thoại"):
        requests.post(f"{BACKEND}/api/reset")
        st.rerun()

try:
    messages = requests.get(f"{BACKEND}/api/messages", timeout=5).json()["messages"]
except Exception as exc:
    st.error(f"Không kết nối được backend tại {BACKEND}. Đã chạy `uvicorn backend.server:app --port 8000` chưa? ({type(exc).__name__})")
    st.stop()

for m in messages:
    role = "user" if m["role"] == "customer" else "assistant"
    avatar = "🧑" if m["role"] == "customer" else "🧑‍💼"
    with st.chat_message(role, avatar=avatar):
        st.write(m["text"])

text = st.chat_input("Nhập tin nhắn của khách...")
if text:
    requests.post(f"{BACKEND}/api/messages", json={"role": "customer", "text": text})
    st.rerun()
