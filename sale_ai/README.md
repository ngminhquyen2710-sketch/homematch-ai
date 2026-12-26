> Catalog hiện tại: Postgres `properties` dùng chung với API/Admin. Chạy migration API trước Sale AI; không có bảng `apartments`, seed hoặc JSON runtime. Xem [quy trình nâng cấp](../docs/architecture/property-catalog.md).

# HomeMatch Demo — Hướng 2 (Sale-first Flow)

Bản demo thử nghiệm cho luồng "Sale trực tiếp nói chuyện với khách → AI trích xuất tiêu chí →
tìm căn hộ phù hợp", theo đúng thiết kế trong PRD của dự án **P-108 / HomeMatch**
(xem `docs/product/HomeMatch_PRD.md` mục 4.2 và 7.1 ở repo chính).

Đây **không phải** bản chính thức của nhóm — là bản đứng độc lập để bạn tự test ý tưởng
trước khi đưa vào repo chung.

---

## Khởi động nhanh để test (đã cài đặt xong trên máy)

> Máy mới, chưa cài gì → làm theo mục **"Cách chạy demo"** ở cuối file trước.

**1. Kết nối Internet.** Chat giữa 2 trang chạy hoàn toàn trên máy, nhưng phần AI cần mạng để gọi Groq (LLM)
và Gemini (embedding), key lấy từ file `.env`. Không có mạng thì AI tự chuyển sang chế độ `rule`, gợi ý kém hơn.

**2. Mở server.** Mở PowerShell, chạy lần lượt:

```bash
cd C:\Users\junif\homematch-demo
```

```bash
.venv\Scripts\python.exe -m uvicorn backend.server:app --host 0.0.0.0 --port 8000
```

Thấy dòng `Uvicorn running on http://0.0.0.0:8000` là xong. **Giữ nguyên cửa sổ này**, đóng là server tắt.

**3. Mở 2 trang.**

*Cách A: cả 2 vai trên cùng 1 máy.* Mở 2 tab (nên chia đôi màn hình):
- Sale: http://localhost:8000/sale
- Khách: http://localhost:8000/customer

*Cách B: người khác đóng vai Khách trên điện thoại / máy khác.* 2 máy phải dùng **cùng 1 mạng Wi-Fi**.
1. Trên laptop chạy `ipconfig`, tìm dòng **IPv4 Address** của Wi-Fi, ví dụ `192.168.1.25`.
2. Trên điện thoại mở `http://192.168.1.25:8000/customer` (thay bằng IP thật).
3. Laptop mở `http://localhost:8000/sale`.

- Lần đầu chạy, nếu Windows hỏi cho Python truy cập mạng (tường lửa) thì bấm **Allow**.
- Điện thoại không vào được: nhiều Wi-Fi quán cà phê / công ty chặn các máy nói chuyện với nhau. Khi đó
  phát hotspot từ điện thoại, cho laptop kết nối vào, rồi chạy lại `ipconfig` để lấy IP mới.

**Lưu ý**
- Trước mỗi kịch bản test mới, bấm **"Xoá hội thoại"**.
- Code AI Copilot nằm ở nhánh `feature/ai-copilot`. Đừng chuyển sang `main`, vì `main` chưa có phần này.
- Tắt server: bấm **Ctrl + C** trong cửa sổ PowerShell.

---

## AI Copilot — trợ lý chạy song song với cuộc chat (luồng mới)

### Ý tưởng: trước và sau

| | Trước | Sau (có Copilot) |
|---|---|---|
| Ai chat với khách | Sale | Sale (không đổi) |
| AI tham gia khi nào | Chỉ **cuối cuộc chat**, khi Sale bấm "Tìm căn hộ" | **Sau mỗi tin nhắn của khách**, tự chạy ngầm |
| AI làm gì | Trích xuất tiêu chí → tìm 3 căn | Gợi ý câu hỏi tiếp theo, cảnh báo yêu cầu không thực tế, báo khi đã đủ thông tin → **rồi mới** tìm 3 căn |
| Rủi ro | Hội thoại thiếu thông tin / khách đòi điều không có trong kho → kết quả rỗng hoặc lệch, Sale phải hỏi lại từ đầu | Sale được nhắc **ngay trong lúc chat**, trước khi tìm |

Khách **không nhìn thấy** Copilot — chỉ trang `/sale` hiển thị.

### Sale thấy gì

Sau mỗi tin của khách, ngay dưới tin đó trên trang `/sale` hiện thẻ **"🤖 AI gợi ý cho Sale"**:

| Mục | Nội dung | Ví dụ |
|---|---|---|
| ⚠ **Cảnh báo** | Yêu cầu mâu thuẫn / không thực tế so với kho | "3PN Quận 2 nhưng chỉ 3 tỷ — căn 3PN Quận 2 rẻ nhất 5.3 tỷ"; "6 người mà cần 1 phòng ngủ"; "Quận 1 — kho không có" |
| **Còn thiếu** | Thông tin thiết yếu chưa có | ngân sách · số phòng ngủ · khu vực |
| 💬 **Câu gợi ý** | 1–3 tin Sale có thể gửi. **Bấm vào → điền sẵn vào ô chat**, Sale sửa rồi tự bấm Gửi | "Dạ, anh/chị cho em xin ngân sách dự kiến ạ?" |
| 📦 **Kiểm tra kho** | Số căn **thật** đang đạt điều kiện bắt buộc; nếu 0 căn thì nới điều kiện nào sẽ có căn | "Nâng ngân sách từ 3 tỷ lên ít nhất 5.3 tỷ → Quận 2 3PN: 3 căn" |
| 🔍 **Tìm phòng** | Chỉ hiện khi **đủ thông tin và kho có căn đạt** | Bấm → chạy pipeline tìm căn cũ, kết quả ở panel phải |

- Khách nhắn nhiều tin → mỗi tin có 1 thẻ. Chỉ thẻ **mới nhất** mở đầy đủ và có nút "Tìm phòng"; thẻ cũ thu gọn
  thành 1 dòng, bấm để xem lại.
- Panel phải hiện **"Hồ sơ nhu cầu"** — tiêu chí AI hiểu được đến thời điểm hiện tại, cập nhật sau mỗi tin khách.
- Nút nhỏ **"Tìm ngay (bỏ qua AI)"** ở panel phải: Sale vẫn tìm được bất cứ lúc nào, không bị phụ thuộc AI.

### Luồng xử lý

```
Khách gửi tin ──► POST /api/messages
                    │  lưu tin, đánh dấu advice[vị trí tin] = "pending"
                    │  giao cho BackgroundTasks chạy Copilot → trả về ngay, chat không bị chặn
                    ▼
   ┌─────────── ai/copilot.py · analyze_conversation(hội thoại đến tin này) ───────────┐
   │ BƯỚC 1 · LLM trích xuất (structured output)                                        │
   │   hồ sơ nhu cầu (cùng "bảng tiêu chí" với pipeline tìm căn) + gia đình/mục đích    │
   │   + thông tin còn thiếu                                                            │
   │ BƯỚC 2 · CODE kiểm tra kho thật (không dùng LLM)                                   │
   │   dùng đúng _hard_filter() của ai/retriever.py → đếm số căn đạt                    │
   │   nếu 0 căn: thử nới từng điều kiện → những căn thật nào sẽ xuất hiện              │
   │ BƯỚC 3 · LLM viết lời khuyên, CHỈ dựa trên dữ kiện bước 2 + bảng giá tóm tắt kho   │
   │   cảnh báo + câu gợi ý (mỗi câu gắn "chủ đề") + ready_to_search                    │
   │ CHỐT CHẶN BẰNG CODE                                                                │
   │   loại câu hỏi về điều khách đã nói · loại cảnh báo sai loại · quyết định nút      │
   └────────────────────────────────────────────────────────────────────────────────────┘
                    │  lưu advice[vị trí tin] = kết quả
                    ▼
Trang /sale poll GET /api/copilot mỗi 1.5s → vẽ thẻ gợi ý dưới đúng tin nhắn
                    │  Sale bấm "🔍 Tìm phòng"
                    ▼
POST /api/find_properties → build_ticket() — pipeline tìm căn CŨ, không đổi gì
```

### Vì sao chia 3 bước mà không để LLM làm 1 lần?

Bản đầu tiên cho LLM làm hết trong 1 lần gọi (đưa kèm bảng giá kho). Khi test, LLM gợi ý
*"anh/chị có thể xem căn 3PN ở Quận 7 với 3 tỷ"* — **sai**, căn 3PN Quận 7 rẻ nhất là 4.3 tỷ. Sale gửi câu này
cho khách là mất uy tín.

→ Tách phần **tính toán** ra cho code (bước 2): số căn đạt, mức ngân sách tối thiểu, khu vực/số phòng thay thế
đều là **kết quả truy vấn database thật**. LLM ở bước 3 chỉ làm việc nó giỏi: **diễn đạt** các dữ kiện đó thành
câu nói tự nhiên, lịch sự. Đổi lại mỗi tin khách tốn 2 lần gọi LLM thay vì 1.

Bước 2 dùng lại **chính** hàm `_hard_filter()` của pipeline tìm căn, nên "kho có 5 căn đạt" ở thẻ gợi ý khớp
với những gì nút "Tìm phòng" sẽ lọc ra.

Các cách nới điều kiện bước 2 thử (chỉ khi đang 0 căn):

| Nới gì | Cách tính |
|---|---|
| Ngân sách | Bỏ điều kiện giá → giá căn rẻ nhất đạt các điều kiện còn lại |
| Khu vực bắt buộc | Giữ ngân sách, bỏ khu vực |
| Số phòng ngủ | Giữ ngân sách, giảm 1 phòng |
| Tiện ích / tầng / hướng / diện tích bắt buộc | Chuyển từ bắt buộc sang ưu tiên |

Mỗi phương án kèm tóm tắt căn thật, vd `Thủ Đức 3PN: 3 căn, 3.6–3.95 tỷ`.

### Chốt chặn bằng code (không tin hoàn toàn vào LLM)

LLM có thể "quên" lời dặn trong prompt. Ví dụ thật gặp khi test: khách nói rõ *"cần 1 căn 2 phòng ngủ"* nhưng
LLM vẫn gợi ý Sale hỏi *"anh/chị muốn mấy phòng ngủ?"*. Vì vậy những quy tắc quan trọng được **code kiểm tra
lại** sau khi LLM trả lời:

| Quy tắc | Cách làm |
|---|---|
| Không hỏi lại điều khách đã nói | LLM phải gắn **chủ đề** cho từng câu gợi ý (`budget`, `bedrooms`, `district`, `household`, `conflict`, `confirm`, `other`). Chủ đề nào hồ sơ đã có giá trị → code **loại** câu đó |
| Không cảnh báo về view / yên tĩnh... | Cảnh báo cũng gắn chủ đề; chủ đề `semantic` bị loại — phần này được xếp hạng theo mô tả căn khi tìm (RAG), không phải mâu thuẫn |
| Câu "xác nhận lại nhu cầu" | Chỉ giữ khi đã đủ thông tin để tìm |
| Nút "Tìm phòng" | Chỉ hiện khi **có ngân sách + số phòng ngủ** VÀ **kho có ≥ 1 căn đạt** VÀ LLM đánh giá sẵn sàng. LLM không tự bật được nút |
| Khu vực ngoài danh sách (vd Quận 1) | Không làm hỏng phân tích — code tách ra, ghi cảnh báo "kho không có" |
| Ngân sách sai đơn vị | LLM trả `3` thay vì `3000000000` → code tự quy đổi |
| Groq từ chối kết quả sai schema (lỗi 400) | Tự thử lại 1 lần; vẫn lỗi → chuyển sang chế độ `rule` |

Ngoài ra hồ sơ đưa cho LLM ở bước 3 được viết thành tiếng Việt, đánh dấu rõ từng mục
**"ĐÃ BIẾT — KHÔNG hỏi lại"** / **"CHƯA BIẾT"** (đưa dict thô như `{'bedrooms_min': 2}` thì LLM hay bỏ qua).

Câu gợi ý khi bấm chỉ **điền vào ô chat**, không tự gửi — Sale luôn là người đọc lại và quyết định cuối cùng.

### Chế độ dự phòng `rule` cho Copilot

Không có API key LLM, hoặc LLM lỗi → Copilot vẫn chạy:
- Trích xuất bằng regex (`ai/extractor.py`, giống chế độ `rule` của pipeline tìm căn).
- Câu gợi ý là **câu mẫu có sẵn** cho ngân sách / số phòng ngủ / khu vực còn thiếu.
- **Vẫn có bước kiểm tra kho** (bước 2) và vẫn có nút "Tìm phòng" theo cùng điều kiện.
- Thẻ gợi ý ghi rõ `rule-based`, kèm lỗi LLM nếu có.

### Các thay đổi trong code

| File | Thay đổi |
|---|---|
| `ai/copilot.py` | **Mới.** `analyze_conversation()`: 3 bước ở trên, chốt chặn, chế độ `rule`. `feasibility_check()`: kiểm tra kho + phương án nới. `inventory_summary()`: bảng giá kho (khu vực × số phòng) cho LLM |
| `backend/server.py` | Sau mỗi tin **của khách**: chạy Copilot bằng `BackgroundTasks` (không chặn request). Lưu kết quả theo vị trí tin nhắn. Thêm `GET /api/copilot`. Có khoá (`threading.Lock`) và số phiên bản hội thoại — bấm "Xoá hội thoại" thì kết quả phân tích cũ về muộn bị bỏ, không lẫn sang hội thoại mới |
| `ui/sale.html` | Thẻ gợi ý chèn trong luồng chat, bấm câu gợi ý để điền ô chat, nút "Tìm phòng" trong thẻ, panel "Hồ sơ nhu cầu", nút phụ "Tìm ngay (bỏ qua AI)". Escape HTML cho mọi nội dung hiển thị |
| `ui_streamlit/sale_app.py` | Hiển thị Copilot tương tự (câu gợi ý dạng khối có nút copy, vì Streamlit không điền sẵn được ô chat) |
| `ai/pipeline.py`, `ai/retriever.py`, `ai/nodes.py`... | **Không đổi** — nút "Tìm phòng" gọi lại đúng pipeline tìm căn cũ |
| `ui/customer.html` | **Không đổi** — khách không thấy Copilot |

### API

| Method | Đường dẫn | Ghi chú |
|---|---|---|
| `POST` | `/api/messages` | Như cũ; nếu `role = "customer"` thì tự chạy Copilot ở nền |
| `GET` | `/api/copilot` | **Mới.** `{"advice": {"<vị trí tin của khách>": {...}}}` |
| `POST` | `/api/find_properties` | Như cũ (nút "Tìm phòng" gọi API này) |
| `POST` | `/api/reset` | Xoá cả hội thoại lẫn gợi ý của Copilot |

Mỗi phần tử trong `advice`:

```jsonc
{
  "status": "pending | done | error",
  "mode": "llm | rule",
  "criteria": { "budget_max": 4000000000, "bedrooms_min": 3, ... },  // cùng bảng tiêu chí với pipeline tìm căn
  "semantic_query": "view sông",
  "missing_info": ["khu vực"],
  "warnings": ["..."],
  "suggested_questions": ["Dạ, anh/chị ..."],
  "ready_to_search": true,
  "feasibility": {
    "matches": 5,                                  // số căn thật đạt điều kiện bắt buộc
    "summary": "Thủ Đức 3PN: 3 căn, 3.6–3.95 tỷ; ...",
    "relax_options": []                             // chỉ có khi matches = 0
  },
  "note": "1 câu tóm tắt tình hình",
  "llm_error": "..."                                 // chỉ có khi LLM lỗi và đã chuyển sang rule
}
```

### Chi phí & độ trễ

- Mỗi tin của khách: **2 lần gọi LLM** (trích xuất + lời khuyên), thường 3–10 giây. Khi Groq từ chối và phải thử
  lại có thể tới ~30 giây. Trong lúc chờ, thẻ hiện "AI đang phân tích..." và chat vẫn dùng bình thường.
- Tin của Sale **không** kích hoạt Copilot.
- Kết quả Copilot chỉ lưu trong bộ nhớ server (giống hội thoại) — mất khi restart.

---

## AI tìm căn hoạt động như thế nào (quan trọng — đọc trước khi test)

> Phần này mô tả **pipeline tìm căn** — chạy khi Sale bấm **"🔍 Tìm phòng"** trong thẻ gợi ý của Copilot
> (hoặc "Tìm ngay (bỏ qua AI)"). Copilot ở trên không thay đổi pipeline này, chỉ quyết định **khi nào** nên tìm.

### Tóm tắt trong 1 phút

Hãy hình dung AI như **một trợ lý môi giới làm việc theo 3 bước**:

1. **Nghe khách nói** rồi ghi các yêu cầu vào **phiếu tìm nhà** có sẵn các ô: ngân sách, số phòng,
   khu vực, tiện ích, tầng, hướng, diện tích. Mong muốn nào **không có ô** trên phiếu (view sông,
   yên tĩnh...) thì ghi vào dòng **"ghi chú thêm"**.
2. **Lọc kho căn hộ theo các ô trên phiếu** — loại ngay những căn không đạt yêu cầu bắt buộc.
3. Trong số căn còn lại, **đọc mô tả từng căn để tìm căn hợp với "ghi chú thêm" nhất**, chọn ra
   3 căn tốt nhất rồi **viết tóm tắt cho Sale**.

Trong code: bước 1 là **tool calling**, bước 2 là **lọc cứng bằng SQL**, bước 3 là **RAG**.

**AI không bao giờ tự bịa ra căn hộ.** LLM chỉ điền phiếu và viết tóm tắt; việc chọn căn nào
luôn do code làm trên dữ liệu thật trong database.

### 4 khái niệm cần biết

| Khái niệm | Là gì | Trong dự án này |
|---|---|---|
| **LLM** | Model ngôn ngữ: hiểu câu nói tự nhiên và viết câu trả lời | Groq `gpt-oss-120b` — điền phiếu tìm nhà + viết tóm tắt |
| **Tool calling** | LLM được cho biết có 1 "công cụ" và **tự quyết định** gọi nó với tham số gì | LLM tự gọi `search_properties(...)` với các tiêu chí nó đọc được từ hội thoại |
| **Embedding** | Biến 1 đoạn văn thành dãy số (vector) để so **độ giống nhau về nghĩa**. Không phải LLM — không hiểu hội thoại, không viết câu trả lời | Gemini `gemini-embedding-001` — so "ghi chú thêm" của khách với mô tả căn hộ |
| **RAG** (Retrieval-Augmented Generation) | Cho LLM **tìm tài liệu liên quan trước (R), đưa vào ngữ cảnh (A), rồi mới viết câu trả lời dựa đúng trên tài liệu đó (G)** — thay vì trả lời theo trí nhớ | R = lọc SQL + so embedding; A = đưa 3 căn tìm được cho LLM; G = LLM viết tóm tắt chỉ từ 3 căn đó |

### Luồng xử lý — theo 1 ví dụ

Khách nói: *"Nhà 4 người, cần 3 phòng ngủ, tối đa 4.8 tỷ. Thích tầng cao, hướng Đông hoặc Đông Nam,
rộng từ 85m². Muốn chỗ yên tĩnh, có view sông."*

```
BƯỚC 1 · LLM đọc hội thoại, gọi tool search_properties (tool calling)
   Ô có trên phiếu (bảng tiêu chí):
     budget_max = 4.8 tỷ · bedrooms_min = 3 (bắt buộc) · area_min = 85 (bắt buộc)
     floor_min = 20 (ưu tiên) · directions = [Đông, Đông Nam] (ưu tiên)
   Không có ô → semantic_query = "yên tĩnh, view sông"
        │
        ▼
BƯỚC 2 · Lọc cứng bằng SQL (chỉ tiêu chí BẮT BUỘC)
   60 căn → bỏ căn đã bán, > 4.8 tỷ, < 3 phòng, < 85m² → còn 11 căn
        │
        ▼
BƯỚC 3 · Xếp hạng 11 căn còn lại
   (a) Điểm ưu tiên: đúng tầng cao +1, đúng hướng +1, ...
   (b) RAG: so "yên tĩnh, view sông" với MÔ TẢ từng căn → căn có "view sông" được cộng thêm
   → lấy top 3
        │
        ▼
BƯỚC 4 · LLM viết tóm tắt cho Sale, CHỈ dựa trên 3 căn vừa tìm được
   Điều lấy từ mô tả (view, môi trường) phải ghi rõ "theo mô tả, chưa xác minh"
```

### Bước 1 — Tool calling: LLM tự điền phiếu

Code: `ai/nodes.py`, `ai/graph.py`, schema tham số ở `ai/schemas.py`.

- LLM được "gắn" (`bind_tools`) đúng 1 công cụ là `search_properties`. Nó đọc hội thoại rồi **tự điền
  tham số** cho công cụ theo **bảng tiêu chí** bên dưới.
- Lượt đầu LLM **bắt buộc** phải gọi công cụ — không được trả lời khi chưa tìm trong kho.
- Tham số được kiểm tra (khu vực, tiện ích, hướng phải nằm trong danh sách hợp lệ). Sai thì báo lỗi
  để LLM sửa và gọi lại — **tối đa 2 lần gọi**. LLM **không được** tự nới lỏng điều kiện bắt buộc
  của khách để "có kết quả".

> **Khác gì cách cũ?** Trước đây code chạy cứng "LLM trích xuất JSON → code tìm → LLM giải thích",
> LLM không được quyết định gì. Giờ LLM là người **chủ động gọi công cụ**, còn bên trong công cụ vẫn
> là code cố định — nên vẫn không bịa được căn hộ.

### Bước 2 — Bảng tiêu chí và lọc cứng

**Nguyên tắc chia việc:** *tiêu chí nào có cột trong database thì để SQL xử lý (chính xác tuyệt đối).
Chỉ những mong muốn KHÔNG có trong bảng mới đưa sang RAG.*

| Khách nói về | Ô trên phiếu (tham số tool) | So với cột DB | Ví dụ |
|---|---|---|---|
| Ngân sách | `budget_max` | `price <=` | "tối đa 4.8 tỷ" |
| Số phòng ngủ | `bedrooms_min` | `bedrooms >=` | "3 phòng ngủ" |
| Khu vực | `districts` | `district IN` | "Quận 2 hoặc Quận 7" |
| Tiện ích | `amenities` | `amenities` chứa | "có hồ bơi", "gần trường học" |
| Tầng | `floor_min` / `floor_max` | `floor >=` / `<=` | "tầng cao" = từ tầng 20 · "tầng thấp" = đến tầng 10 |
| Hướng | `directions` | `direction IN` | "hướng Đông hoặc Đông Nam" |
| Diện tích | `area_min` | `area_m2 >=` | "rộng từ 85m²" |
| **Mọi thứ khác** | **`semantic_query`** | so nghĩa với `description` | "yên tĩnh", "view sông", "thoáng mát" |

Mỗi tiêu chí trong bảng có cờ **bắt buộc / ưu tiên**, LLM chọn theo cách khách nói:

| Khách nói | Loại | Hệ thống làm gì |
|---|---|---|
| "**cần**, **phải**, **chỉ**, **tối đa**, **ít nhất**..." | **Bắt buộc** | **Lọc cứng**: căn không đạt bị **loại hẳn** |
| "**thích**, **ưu tiên**, **nếu được**, **tầm**..." | **Ưu tiên** | **Cộng điểm**: căn không đạt **vẫn giữ**, nhưng ghi vào mục "Đánh đổi" |

Ví dụ: "**phải** hướng Đông" → chỉ còn căn hướng Đông. "**Thích** hướng Đông" → căn hướng Đông được
cộng điểm, căn hướng khác vẫn có thể được đề xuất kèm ghi chú *"hướng Tây Nam, không phải hướng ưu tiên"*.

### Bước 3 — Xếp hạng và RAG cho phần mơ hồ

Code: `ai/retriever.py`, `ai/embeddings.py`.

Các căn đã qua bước lọc được chấm điểm:

```
điểm xếp hạng = điểm ưu tiên  +  3 × độ giống về nghĩa (0..1)
```

- **Điểm ưu tiên** — từ các tiêu chí *ưu tiên* trong bảng: đúng khu vực **+2**; mỗi tiện ích, đủ số
  phòng, đúng tầng, đúng hướng, đủ diện tích **+1**; giá sát ngân sách (≥ 85%) **+1**.
- **Độ giống về nghĩa (RAG)** — so `semantic_query` với **mô tả** từng căn bằng embedding.
  Chỉ đem **mô tả** đi so, **không** đem giá, số phòng, tầng, hướng... vì:
  1. Các thông tin đó SQL đã xử lý rồi — so thêm lần nữa là **tính điểm 2 lần**.
  2. Embedding **so con số rất kém**: nó không hiểu "tầng 30 cao hơn tầng 5", "Đông" dễ bị nhầm với
     "Đông Bắc". SQL thì luôn đúng.
  3. Mô tả là phần duy nhất SQL không đọc được — để RAG tập trung vào đó thì kết quả rõ ràng hơn.
- Căn đã bị loại ở bước 2 **không bao giờ** được cứu lại nhờ điểm ở bước này.
- Lấy **3 căn** điểm cao nhất, kèm 2 mục cho Sale đọc nhanh:
  - **Ưu điểm** — chỉ lấy từ tiêu chí *ưu tiên* mà khách đã nêu và căn này đáp ứng được (vd khách thích
    gần hồ bơi/view, căn có → ghi "gần hồ bơi").
  - **Nhược điểm** — gộp 2 loại: tiêu chí ưu tiên căn **không** đáp ứng (đánh đổi, vd "hướng Tây Nam,
    không phải hướng ưu tiên") và các điểm lấy từ mô tả nhưng **chưa xác minh** (vd "có tiếng ồn" nếu mô
    tả có nhắc, trừ dòng ghi chú chung "mô tả chưa xác minh" — dòng đó đã hiện riêng cạnh mô tả căn).
- Sale bấm vào tên dự án trong thẻ kết quả → mở **tab mới** tới trang chi tiết căn (`/homes/{id}`),
  giống cơ chế đã có sẵn ở phía khách hàng.

Vector mô tả được tính sẵn và lưu trong bảng `apartment_embeddings` (SQLite). Mô tả căn nào thay
đổi thì chỉ căn đó được tính lại.

### Các câu hỏi thường gặp về thiết kế

**Sao không đưa hết thuộc tính cho RAG tìm luôn cho gọn?**
Vì RAG (embedding) chỉ đo "nghe có giống nhau không", không so sánh được số và không đảm bảo điều
kiện. Khách nói "tối đa 4.8 tỷ" thì phải loại chắc chắn căn 5 tỷ — việc đó SQL làm đúng 100%, RAG thì
không. Nên: **lọc chính xác trước, RAG chỉ lo phần mơ hồ còn lại.**

**Khách không có mong muốn mơ hồ nào thì sao? Có còn dùng LLM không?**
`semantic_query` rỗng → **bỏ qua bước so embedding**, chỉ xếp theo điểm ưu tiên. Nhưng **LLM vẫn chạy
đầy đủ**: vẫn đọc hội thoại để gọi tool và vẫn viết tóm tắt. Embedding và LLM là 2 thứ khác nhau —
bỏ embedding không làm mất LLM. Khi đó vẫn là RAG, chỉ là bước tìm (R) dùng SQL thay vì vector.

**Khách nói "bắt buộc gần metro" mà bảng không có ô này?**
RAG chỉ **xếp hạng**, không **loại** được căn nào → hệ thống **không đảm bảo** được điều kiện này.
LLM sẽ đưa "gần metro" vào `semantic_query` **và** ghi cảnh báo vào `unclear`, hiện trên giao diện
để Sale tự kiểm tra với khách. Nếu yêu cầu kiểu này xuất hiện thường xuyên → nên **thêm cột vào
database và thêm 1 dòng vào bảng tiêu chí** để lọc chính xác được.

**Vì sao cần 2 API key?**
- `GROQ_API_KEY` cho **LLM** (Groq không có dịch vụ embedding).
- `GOOGLE_API_KEY` cho **embedding** (Gemini, hỗ trợ tiếng Việt tốt, có gói miễn phí).

Thiếu `GOOGLE_API_KEY` → app **vẫn chạy bình thường**, chỉ mất phần so nghĩa với mô tả (giao diện
Sale ghi rõ "Chỉ xếp hạng theo điểm ưu tiên"). Thiếu key LLM → chuyển sang chế độ `rule` (bên dưới).

**Mô tả căn hộ có đáng tin không?**
Mô tả listing trong `properties` là thông tin nguồn chưa được xác minh. Mọi thông tin lấy từ mô tả (view, môi
trường xung quanh) luôn được đánh dấu **"chưa xác minh"** trên giao diện và trong lời tóm tắt.

### Chế độ dự phòng `rule` (không cần API key)

Khi không có key LLM, hoặc LLM bị lỗi/chậm (theo NFR-04 của PRD), `ai/pipeline.py` tự chuyển sang:
- **Trích xuất bằng regex** (`ai/extractor.py`): bắt các mẫu như "2.5 tỷ", "3PN", tên quận, tên tiện ích.
- **Lọc & xếp hạng** (`ai/matcher.py`): như bước 2–3 nhưng không có RAG, chưa hỗ trợ tầng/hướng/diện tích.
- Không có đoạn tóm tắt.

Kết quả trả về có `mode: "llm"` hoặc `mode: "rule"`; nếu phải chuyển do lỗi sẽ có thêm `llm_error`.

### Cấu hình (`.env`, `config.py`, `ai/llm.py`)

| Biến | Dùng cho | Ghi chú |
|---|---|---|
| `LLM_PROVIDER` | Chọn LLM | `groq` (đang dùng), `mistral`, `openai`. `gemini` **không dùng cho chat** (chưa hỗ trợ tool calling) → chạy `rule` |
| `GROQ_API_KEY` / `MISTRAL_API_KEY` / `OPENAI_API_KEY` | Key của LLM tương ứng | |
| `MODEL_NAME` | Tên model LLM | Phải hỗ trợ tool calling |
| `GOOGLE_API_KEY` | Embedding (RAG) | Độc lập với `LLM_PROVIDER` |
| `EMBEDDING_MODEL`, `EMBEDDING_DIM` | Model & số chiều embedding | Mặc định `gemini-embedding-001`, 768 |

---

## Trợ lý AI tư vấn trực tiếp cho khách (trang `/chat`)

Khác Copilot (chỉ Sale đọc, Sale tự lọc lại), trợ lý này **trả lời thẳng cho khách**. Trước đây trang chat
của khách chỉ có nhãn "Tư vấn AI: Sắp ra mắt"; nay thành nút **"Tư vấn AI"**. Khách bấm vào thì khung chat
chuyển sang trợ lý, bấm lại để quay về chat với chuyên viên.

### Khách thấy gì
- Câu trả lời ngắn (tối đa ~4 câu) + **thẻ căn** bên dưới: tên/dự án, mã, khu vực, số PN, diện tích, giá,
  trạng thái, vài ý chính, link "Xem chi tiết" (`/homes/{id}`, tab mới).
- Dòng nhắc cố định: thông tin tham khảo, **giá cuối, chính sách và giữ căn do chuyên viên xác nhận**.
- Nút **"Gửi cho chuyên viên"**: gửi tóm tắt nhu cầu + mã các căn AI đã gợi ý vào cuộc chat thật với Sale.
- Lịch sử trợ lý chỉ lưu trong tab hiện tại (`sessionStorage`); mỗi lượt gửi tối đa 20 tin gần nhất.

### Dùng lại gì, thêm gì
Không thêm model hay API key mới — dùng chung `GROQ_API_KEY`/`MODEL_NAME` với Copilot và
`gemini-embedding-001` cho xếp hạng theo mô tả.

| Bước | Làm bằng | Ghi chú |
|---|---|---|
| Hiểu tiếng Việt, viết tắt tiền ("4 tỷ rưỡi", "900tr", "3 tỷ 5"), số phòng, khu vực | `analyze_conversation()` của Copilot (LLM + code ghi đè) | Lời AI được coi như lời Sale trong hội thoại |
| Làm rõ nhu cầu và mâu thuẫn | Phân tích Copilot + code kiểm tra sẵn sàng | Gửi trực tiếp một câu hỏi mỗi lượt; chưa gửi thẻ căn khi còn thiếu thông tin hoặc cần thống nhất điều kiện. Khách từ chối cung cấp có thể xem căn tham khảo |
| Thành phố và chi tiết tùy chọn | `cities` lọc riêng với `districts`; ghi nhớ chi tiết khách chưa biết | Hà Nội là phạm vi hợp lệ, không cần bắt khách chọn thêm quận. Không hỏi lại diện tích/số người khách chưa biết và không đưa cảnh báo nội bộ của Sale vào lời trả lời |
| Giai đoạn giữa của chatbot khách | Hỏi ưu tiên/yêu cầu thêm → tóm tắt tiêu chí → xin xác nhận tìm | Chỉ áp dụng cho chatbot khách, không thay đổi Copilot của Sale. Khách yêu cầu tìm ngay có thể bỏ qua bước tùy chọn. Sau khi đã gửi căn, câu hỏi tiếp theo cập nhật tìm kiếm hiện tại thay vì khởi động lại phần hỏi nhu cầu |
| Ví dụ khu vực trong câu hỏi | Khu vực từ các căn vượt bộ lọc nhu cầu hiện tại | Giữ ngân sách, số phòng và điều kiện bắt buộc; không lấy ví dụ từ toàn bộ kho. Chưa có bằng chứng thì hỏi khu vực không kèm ví dụ |
| Lọc căn **còn mở bán** | Code — `Property.searchable()` (AVAILABLE, đang hiện) | Chỉ tìm sau khi nhu cầu đã rõ; AI không thể giới thiệu căn đã bán/giữ chỗ |
| Khách gõ khu vực | Code — khu vực thành điều kiện bắt buộc | Không có căn → hỏi khách về hướng điều chỉnh |
| 0 căn đạt | Code — `relax_plans()` | Trình bày phương án có căn trong kho và hỏi khách chọn hướng điều chỉnh đó; không nối câu hỏi tùy chọn không liên quan, không tự tăng ngân sách hoặc đổi khu vực để gửi căn |
| Hỏi đích danh mã căn | Code — `resolve_unit_refs()` | Báo còn bán / đang giữ chỗ / đã bán / không có mã |
| Ý chính trên thẻ căn | `highlights_for()` (LLM, có cache) | Chạy **song song** với bước viết câu trả lời |
| Viết câu trả lời | Câu Copilot gửi trực tiếp khi hỏi/làm rõ; LLM viết từ dữ kiện khi giới thiệu căn | Một câu hỏi tiếp theo, không hiển thị ba lựa chọn nội bộ cho khách |
| Kiểm tra câu trả lời | Code (bên dưới) | Vi phạm → thay bằng câu mẫu |

### Chốt chặn (không tin hoàn toàn vào LLM)
1. **Đầu vào — API chính**, trước khi gọi LLM, không tốn token: chặn prompt injection (kể cả trong tin cũ do
   trình duyệt gửi lên) và câu hỏi ngoài phạm vi bất động sản (dùng lại regex guardrail của `src/agent/nodes.py`).
   Bị chặn → trả câu cố định.
2. **Che PII** như Copilot: chỉ SĐT/CCCD, giữ mã căn có thật trong kho và số tiền.
3. **Chỉ trường công khai** của căn ra ngoài (`PUBLIC_FIELDS`): không có mô tả gốc, `verified_info`/`unverified_info`.
4. **Khách mặc cả / xin cam kết** (bớt, chiết khấu, giữ căn, đặt cọc, vay, pháp lý, bàn giao…): số tiền trong
   câu đó **không bị coi là ngân sách** ("bớt cho em 200 triệu" ≠ ngân sách 200tr) và câu trả lời bắt buộc
   chuyển cho chuyên viên.
5. **Đầu ra**: câu trả lời bị loại nếu
   - có cụm cam kết (giảm giá, giữ căn, cam kết, chắc chắn, lãi suất, sinh lời, sổ hồng, bàn giao…) mà câu đó
     không phải câu từ chối / chuyển chuyên viên;
   - có **số tiền không xuất hiện trong dữ kiện hay lời khách** (lệch > 1,5%);
   - khách mặc cả nhưng câu trả lời không nhắc chuyên viên.
6. LLM lỗi / hết hạn mức / bị chặn → **câu trả lời mẫu** do code soạn từ đúng dữ kiện (`mode: "rule"`).

### API
```
Trình duyệt → POST /api/hm/customer/assistant      (cần phiên khách hợp lệ, chống spam 10 lượt/phút/phiên)
              {"messages": [{"role": "customer"|"assistant", "text": "..."}]}   (≤ 30 tin, mỗi tin ≤ 2000 ký tự)
API chính  → POST sale-ai /api/ai/assistant          (X-Sale-AI-Token)
Trả về: {reply, mode: llm|rule|guardrail, kind, relaxed_label, units[], referenced_units[], missing_unit_refs[], criteria}
```
`kind`: `match` (đúng nhu cầu hoặc căn tham khảo khi khách từ chối cung cấp chi tiết) ·
`ask` (hỏi thông tin còn thiếu) · `conflict` (trao đổi mâu thuẫn/phương án điều chỉnh, chưa gửi thẻ căn) ·
`outside` (khu vực ngoài phạm vi bán). Lịch sử cũ có thể còn các loại phương án nới lỏng.

### Cấu hình cần có
- `HM_SALE_AI_TOKEN` **giống nhau** ở service api và sale-ai (thiếu → API chính không gọi được sale-ai, cả
  Copilot lẫn trợ lý).
- Chế độ multi-tenant (`HM_TENANT_ENFORCEMENT=true`): trợ lý **tắt** và báo khách chat với chuyên viên — phiên
  khách chưa có ủy quyền ký gọi worker (chỉ MEMBER/API).

### Code
| File | Vai trò |
|---|---|
| `sale_ai/ai/assistant.py` | Pipeline: phân tích → tìm căn → dữ kiện → viết trả lời → kiểm tra |
| `sale_ai/backend/bridge.py` | `POST /api/ai/assistant` (dùng chung slot worker với `/find`) |
| `src/api/routes/assistant.py` | Cửa chặn phía API chính: phiên khách, guardrail, che PII |
| `web/components/CustomerAssistant.jsx` | Giao diện trợ lý + nút gửi cho chuyên viên |
| `tests/unit/test_saleai_assistant.py` | Đọc tiền, chặn cam kết/số tiền lạ, mặc cả, trường công khai |

### Độ trễ & giới hạn đã biết
- ~12 giây/lượt (phân tích hội thoại ~10s — bước dùng chung với Copilot; ý chính ~3s chạy song song; viết trả
  lời ~2–3s). Chạm giới hạn tốc độ của Groq có lúc 40–50 giây hoặc rơi về câu mẫu.
- Dùng chung hạn mức Groq với Copilot của Sale (chưa tách hạn mức riêng — theo yêu cầu hiện tại).
- LLM đôi khi diễn đạt chưa gọn (hỏi 2 câu, gộp khu vực khi tóm tắt); giá và cam kết thì luôn qua kiểm tra code.

---

## Che thông tin cá nhân khách hàng (PII) trước khi gửi cho LLM ngoài

### Phạm vi: CHỈ che số điện thoại và CCCD/CMND

Copilot, pipeline tìm căn (Groq) và backend chính (Gemini) đều đưa hội thoại vào prompt gọi LLM bên
ngoài. Trước khi gửi, `mask_pii()` thay:

| Loại | Thay bằng | Cách nhận |
|---|---|---|
| Số điện thoại | `[SĐT]` | Bắt đầu `0` hoặc `+84`, theo sau 9–10 chữ số (cho phép cách/`.`/`-` xen giữa) |
| CCCD (12 số) / CMND (9 số) | `[CCCD]` | Đúng 9 hoặc 12 chữ số liên tiếp, không dính số khác |

**Không che tên và email** (quyết định của nhóm). Từng che tên bằng regex (mẫu "tên là...", danh sách
họ phổ biến) và thử cả model NER, nhưng regex hay che nhầm — ví dụ *"Quận Hoàng Mai"* bị thành
*"Quận [TÊN]"* vì "Hoàng" trùng họ — còn model NER quá nặng để deploy (~1.4GB). Đã gỡ cả hai.

Chỉ áp dụng cho **bản sao gửi ra ngoài** — không sửa dữ liệu lưu DB, không ảnh hưởng những gì
Sale/khách nhìn thấy (Sale vẫn cần SĐT thật để liên hệ khách).

### Không che nhầm mã căn và số tiền

Mã căn Nhà Tốt (9 chữ số) và số tiền viết liền (`900000000`) trùng định dạng CMND/CCCD. Một con số
chỉ bị che khi không có bằng chứng nó là mã căn hay số tiền. Thứ tự quyết định:

1. **Đứng sau "CCCD / CMND / căn cước / chứng minh / hộ chiếu"** → luôn che, kể cả khi trùng mã căn.
2. **Dạng SĐT** (bắt đầu `0`/`84`, 10–11 số) → luôn che, kể cả khi đứng sau chữ "căn".
3. **Mã căn theo ngữ cảnh** → giữ: đứng sau "căn / căn hộ / mã căn / căn số / nhà", hoặc có tiền tố
   chữ (`APT012`, `NHATOT-177707045`).
4. **Số trần không ngữ cảnh** ("177707045 còn không ạ") → tra **kho nội bộ** (bảng `properties`):
   có căn mang mã này → giữ; không có → che. Tra kho diễn ra trong hệ thống, TRƯỚC khi gửi gì ra ngoài.
5. **Số tiền** → giữ: đi kèm đơn vị (đ, đồng, VND, triệu, tr, tỷ), đứng sau từ chỉ giá (ngân sách, giá,
   tầm, khoảng, tối đa, dưới, trên), hoặc có từ 5 số 0 ở đuôi (`900000000`).

### Nơi áp dụng

| File | Áp dụng ở đâu |
|---|---|
| `src/api/routes/sale_ai.py` | Backend chính tra kho (`existing_unit_codes`) rồi che tin nhắn **trước khi chuyển sang Sale AI**; che lại kết quả trả về (giữ nguyên các trường mã căn) |
| `ai/copilot.py`, `ai/llm_pipeline.py` | Sale AI tra kho (`resolve_unit_refs`) rồi che transcript trước khi gọi Groq |
| `src/agent/nodes.py` (`extract_node`) | Che tin nhắn trước khi đưa vào prompt Gemini |

Code: `ai/extractor.py` (Sale AI) và bản sao `src/core/pii.py` (backend chính — 2 Docker image độc lập,
không import chung được). Test: `tests/unit/test_pii.py`.

### Tự kiểm tra (không cần đọc code)

`scripts/check_pii.py` đọc **đúng tin nhắn thật** đã lưu trong Postgres của 1 hội thoại (mặc định lấy
hội thoại mới nhất), chạy `analyze_conversation()`, chặn lại đúng nội dung sẽ gửi cho Groq để in song
song với nội dung gốc — tự đối chiếu xem SĐT/CCCD còn sót không:

```bash
docker compose --env-file data/homematch.env exec sale-ai python -m scripts.check_pii [conversation_id]
```

### Giới hạn đã biết

- Tên và email của khách được gửi nguyên cho LLM (theo quyết định không che).
- Số CMND 9 số gõ **không kèm** từ khoá CCCD/CMND và **trùng khít** mã một căn đang có trong kho sẽ
  không bị che (xác suất cực nhỏ: vài trăm căn trên 10⁹ khả năng; CCCD 12 số không thể trùng mã 9 số).
- Nếu đổi định dạng mã căn (dài hơn, tiền tố khác) cần cập nhật regex nhận diện mã căn.

---


## Cấu trúc thư mục

```
homematch-demo/
├── config.py                # Đọc cấu hình từ .env (provider, model, API key, DB, port)
├── .env.example             # Mẫu file .env
├── data/
│   ├── conversations.jsonl # ví dụ hội thoại; không phải catalog runtime
│   └── conversations.jsonl  # 150 hội thoại mẫu (tham khảo, không dùng để train)
├── ai/
│   ├── copilot.py           # AI Copilot: gợi ý câu hỏi / cảnh báo cho Sale sau mỗi tin của khách
│   ├── pipeline.py          # build_ticket(): chọn chế độ llm / rule + fallback
│   ├── llm_pipeline.py      # Chạy agent LangGraph, đóng gói kết quả
│   ├── graph.py             # Graph agent ⇄ tools
│   ├── nodes.py             # System prompt, node agent (bind_tools) và node tools
│   ├── state.py             # AgentState (messages, search_args, search_result)
│   ├── schemas.py           # Pydantic: Criteria, SearchArgs (tham số tool)
│   ├── tools.py             # Định nghĩa tool search_properties
│   ├── retriever.py         # Retrieval: lọc cứng SQL + xếp hạng ưu tiên & ngữ nghĩa
│   ├── embeddings.py        # Gọi Gemini embedding (REST) + cosine similarity
│   ├── llm.py               # Khởi tạo LLM theo provider
│   ├── gemini_client.py     # Client REST cho Gemini chat (hiện không còn dùng)
│   ├── extractor.py         # Trích xuất bằng regex (chế độ rule)
│   └── matcher.py           # Lọc cứng + xếp hạng trên JSON (chế độ rule)
├── db/
│   ├── database.py          # SQLAlchemy engine / session
│   └── models.py            # Model Apartment, ApartmentEmbedding
├── scripts/
│   └── generate_descriptions.py # công cụ dữ liệu lịch sử, không dùng để nạp catalog
├── backend/
│   └── server.py            # FastAPI: lưu hội thoại, chạy Copilot ở nền, expose API cho giao diện
├── ui/
│   ├── customer.html        # Giao diện vai Khách hàng
│   └── sale.html            # Giao diện vai Sale (thẻ gợi ý AI trong luồng chat + nút "Tìm phòng")
├── ui_streamlit/
│   ├── customer_app.py      # Giao diện Streamlit thay thế — vai Khách
│   └── sale_app.py          # Giao diện Streamlit thay thế — vai Sale
└── requirements.txt
```

---

## Cách chạy demo

```bash
cd homematch-demo
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
copy .env.example .env          # điền GROQ_API_KEY (LLM) và GOOGLE_API_KEY (embedding)
uvicorn backend.server:app --reload --port 8000
```

Server kiểm tra schema `properties` và `property_embeddings` đã được API migration tạo. Nếu chưa có, startup báo lỗi. Service không tự tạo, xoá hoặc nạp dữ liệu catalog.

Sau đó mở **2 tab trình duyệt**:
- `http://localhost:8000/customer` — đóng vai Khách hàng
- `http://localhost:8000/sale` — đóng vai Sale

**Hoặc** dùng giao diện Streamlit (backend FastAPI vẫn phải đang chạy ở port 8000):

```bash
streamlit run ui_streamlit/customer_app.py --server.port 8501
streamlit run ui_streamlit/sale_app.py --server.port 8502
```

Cả 2 giao diện cùng đọc/ghi chung **1 hội thoại**, lưu tạm trong bộ nhớ server (mất khi restart).
Dữ liệu căn hộ và nhà ở được lưu trong Postgres dùng chung. Sửa qua Admin API; cả chế độ LLM và rule đọc cùng catalog, chỉ tìm bản ghi published, không archived, AVAILABLE và có dự án công khai nếu liên kết dự án.

## Cách test

1. Gõ qua lại vài tin nhắn giữa 2 tab (đóng cả 2 vai). Sau **mỗi tin của khách**, tab Sale hiện thẻ
   **"🤖 AI gợi ý cho Sale"** ngay dưới tin đó (mất vài giây). Kịch bản thử mâu thuẫn:
   - Khách: "Nhà anh 4 người, muốn căn 3 phòng ngủ ở Quận 2 view sông, tầm 3 tỷ thôi"
     → AI cảnh báo 3PN Quận 2 rẻ nhất 5.3 tỷ, gợi ý câu nhắc khách nới ngân sách/khu vực, chưa có nút Tìm phòng
   - Bấm 1 câu gợi ý để điền vào ô chat, sửa nếu cần rồi gửi
   - Khách: "Vậy anh tăng lên tối đa 4 tỷ, khu vực nào cũng được, vẫn cần 3 phòng ngủ"
     → Kho có căn đạt → thẻ gợi ý hiện nút **🔍 Tìm phòng**
   - Thử thêm: "Nhà mình 6 người, cần căn 1 phòng ngủ ở Quận 1" (sai số phòng + khu vực kho không có)
2. Bấm **🔍 Tìm phòng** trong thẻ gợi ý (hoặc "Tìm ngay (bỏ qua AI)" ở panel phải)
3. Xem panel bên phải: tiêu chí AI trích xuất (kèm "nhu cầu mô tả" dùng cho tìm theo ngữ nghĩa),
   cách xếp hạng đã dùng, danh sách căn hộ kèm mô tả / lý do / đánh đổi, và đoạn tóm tắt cho Sale
   - Thử "thích tầng cao, hướng Đông, rộng từ 85m², muốn yên tĩnh có view sông": tầng/hướng/diện tích
     vào bảng tiêu chí, chỉ "yên tĩnh, view sông" vào `semantic_query` (xếp hạng ngữ nghĩa cần `GOOGLE_API_KEY`)
   - Thử "bắt buộc gần metro": không có trong bảng → hiện ở mục cảnh báo (`unclear`) cho Sale kiểm tra
4. Bấm "Xoá hội thoại" để reset và thử kịch bản khác

Muốn test chế độ `rule`, xoá (hoặc để trống) API key của `LLM_PROVIDER` trong `.env` rồi restart server.

## Giới hạn đã biết
- Bộ dữ liệu `conversations.jsonl` khá lặp khuôn mẫu (do AI sinh dữ liệu tạo theo template) —
  chỉ dùng để tham khảo, không phản ánh đúng độ đa dạng hội thoại thực tế.
- Chế độ `rule` xử lý sai nếu khách nói không khớp mẫu regex (ví dụ ngân sách bằng chữ
  "hai tỷ rưỡi" thay vì "2.5 tỷ"). Chế độ `llm` xử lý được các trường hợp này.
- Logic lọc cứng / điểm ưu tiên bị lặp ở `ai/matcher.py` (rule) và `ai/retriever.py` (llm) —
  khi sửa cách chấm điểm cần sửa cả 2 file. Chế độ `rule` chưa hỗ trợ tầng / hướng / diện tích.
- RAG chỉ tìm được điều có trong `description`: khách hỏi "gần metro" mà không mô tả nào nhắc tới
  thì phần ngữ nghĩa không giúp được gì.
- LLM vẫn có thể diễn đạt sai nhẹ khi tóm tắt (ví dụ gộp tiện ích của các căn thành "các căn đều có…").
  Số liệu trên thẻ căn hộ lấy thẳng từ database nên luôn đúng; Sale nên đối chiếu với thẻ.
- Mỗi tin của khách, Copilot gọi LLM **2 lần** (trích xuất + viết gợi ý), thường 3–10 giây; Groq đôi khi từ chối
  tool call sai schema → tự thử lại 1 lần (có thể tới ~30 giây). Khách nhắn liên tiếp thì mỗi tin có 1 thẻ gợi ý,
  chỉ thẻ mới nhất mở đầy đủ và có nút "Tìm phòng"; thẻ cũ thu gọn, bấm để xem lại.
- Câu gợi ý của Copilot vẫn do LLM viết — đã ràng buộc chỉ dùng số liệu từ bước kiểm tra kho, nhưng Sale nên đọc
  lại trước khi gửi (đó là lý do bấm gợi ý chỉ **điền** vào ô chat chứ không tự gửi).
- Mỗi lần bấm "Tìm phòng" ở chế độ `llm` gọi LLM ít nhất **2 lần** (gọi tool + tóm tắt), tối đa 3,
  cộng 1 lần embedding cho `semantic_query`.
- Với 60 căn, similarity được tính bằng Python thuần trên vector lưu trong SQLite. Kho lớn hơn
  (hàng chục nghìn căn) nên chuyển sang vector DB (sqlite-vec, pgvector, Chroma...).
