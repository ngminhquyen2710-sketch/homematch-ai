# Sale AI trong P-108

Thư mục này là toàn bộ bản demo Sale AI (code, dữ liệu 60 căn, prompt) được giữ nguyên, chạy thành một
service riêng ở cổng **8100**. Trang `/staff/chat` của P-108 dùng nó cho:

- Thẻ **AI gợi ý cho Sale** trong luồng chat, xuất hiện sau tin mới nhất của khách và ẩn khi Sale đã nhắn tiếp
- Tab **AI Sale** ở cột phải: hồ sơ nhu cầu, kết quả tìm căn, tóm tắt cho Sale (thu gọn)
- Nút **Tìm luôn**: khi thiếu ngân sách hoặc số phòng ngủ, trả về 3 căn ở 3 phân khúc giá

So với bản demo, có 2 thay đổi:

- `backend/bridge.py` (file mới): nhận tin nhắn thật từ trang `/staff/chat`, rồi gọi lại đúng
  `analyze_conversation()` và `build_ticket()`.
- `ai/copilot.py`: khách từ chối cung cấp thông tin (ví dụ "không thể cung cấp thêm") thì AI không hỏi lại,
  không cảnh báo, và gợi ý Sale gửi căn ở nhiều mức giá.

## Chạy local

```powershell
cd sale_ai
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env   # điền GROQ_API_KEY (LLM) và GOOGLE_API_KEY (embedding)
.venv\Scripts\python -m uvicorn backend.bridge:app --port 8100
```

Next.js chuyển `/api/ai/*` sang `HM_SALE_AI_INTERNAL` (mặc định `http://127.0.0.1:8100`, xem `web/next.config.mjs`).
Lần chạy đầu, nếu bảng `apartments` chưa có trong Postgres (`DATABASE_URL`), service tự tạo bảng và nạp
từ `data/apartments.json`.

## Lưu ý

- Kho căn của Sale AI (60 căn, bảng `apartments`/`apartment_embeddings`) và 75 căn của P-108 dùng **chung 1
  database Postgres** (`hm`) nhưng là 2 bảng riêng biệt, không đụng nhau. Mã căn AI gợi ý (APT001...)
  không dùng được với nút "Duyệt & Gửi" của tab Khớp căn.
- `/api/ai/*` chưa kiểm tra đăng nhập Sale, nên chỉ dùng cho demo local.
- `docker-compose.yml` chưa có service cho Sale AI.
