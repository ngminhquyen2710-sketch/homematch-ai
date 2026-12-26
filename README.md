# HomeMatch — Tư vấn căn hộ bằng AI và chuyên viên

HomeMatch giúp người mua nêu và sửa nhu cầu trong hội thoại. AI hỗ trợ trích xuất tiêu chí; code đối chiếu kho; Sale kiểm tra rồi gửi gợi ý cho khách. Workspace/API đại lý hỗ trợ quản lý quyền, dữ liệu và mức sử dụng.

Staff đăng nhập tại `/staff/login`.

## Cấu trúc repository

```text
homematch-ai/
├── README.md                Tài liệu hướng dẫn chính
├── docs/
│   ├── architecture.md      Tài liệu kiến trúc hệ thống
│   └── evaluation.md        Báo cáo đánh giá và kiểm thử
├── src/                     Source Code: API, nghiệp vụ, schema/migrations và worker
├── sale_ai/                 Private Sale AI service
├── ai_ops/                  Provider controls và observability
├── web/                     Next.js frontend và Playwright specs
├── tests/                   Pytest unit/integration/evaluation
├── eval/                    Evaluation code và datasets
├── .github/workflows/       CI/CD workflows
├── Dockerfile               Multi-stage container build
└── docker-compose.yml       Compose stack (db, api, sale-ai, web, checks)
```

## Kiến trúc tổng quan

Next.js gọi FastAPI qua web proxy. API kiểm tra quyền, đọc PostgreSQL và điều phối durable jobs; worker gọi private Sale AI/provider khi được policy và budget cho phép. Sale kiểm tra gợi ý trước khi gửi. Cloudinary phục vụ ảnh; LangSmith nhận sanitized traces khi được bật.

## Cài đặt, cấu hình và kiểm thử


### Công nghệ

| Tầng | Công nghệ | Vai trò |
|---|---|---|
| **AI Agent** | LangGraph + Sale AI; Gemini (`gemini-3.5-flash-lite` / `gemini-3.1-flash-lite`) cùng bộ điều phối đa nhà cung cấp | Trích xuất nhu cầu sang cấu trúc chuẩn; job tenant có policy, budget và usage ledger |
| **Vector Search** | PostgreSQL `property_embeddings` + Gemini embedding | Vectors mô tả dùng chung, do Sale AI quản lý; tenant tìm căn miễn phí không gọi embedding mới |
| **Backend** | FastAPI + Python 3.12 + Argon2 | RESTful API, kiểm soát phiên, rate limit và phân quyền |
| **Database** | PostgreSQL 17 | Catalog `properties`, RLS theo tenant, durable jobs, credit ledger, provider receipts và audit trail |
| **Frontend** | Next.js 16 + React 19 + CSS / CSS Modules | Chat khách, Sale, workspace đại lý, platform và diagnostics riêng theo vai trò |
| **DevOps** | Docker + Docker Compose | Compose cho db/api/sale-ai/web; tenant dispatcher và lifecycle worker triển khai riêng |

---

### Cài đặt và chạy

#### Bảng biến môi trường (Environment Variables)

Các biến môi trường được khai báo trong file `.env` (tham khảo mẫu tại `.env.example`):

| Tên biến | Khi cần | Mục đích |
|---|---|---|
| `HM_DATABASE_URL` | Có | Kết nối database ứng dụng. |
| `HM_POSTGRES_PASSWORD` | Có với Compose | Mật khẩu database; tự cấp, không commit. |
| `HM_ORIGIN, CORS_ORIGINS` | Theo môi trường | Origin frontend được phép. |
| `HM_API_INTERNAL, HM_SALE_AI_INTERNAL` | Theo môi trường | Địa chỉ proxy tới API/private AI. |
| `HM_SALE_AI_TOKEN` | Có với Sale AI | Secret xác thực private service. |
| `GEMINI_API_KEY, HM_GEMINI_MODEL, HM_GEMINI_FALLBACK_MODEL` | Có | Khóa API và tên mô hình Gemini cho luồng trích xuất nhu cầu. |
| `LLM_PROVIDER, MODEL_NAME` | Theo cấu hình | Chọn nhà cung cấp và tên mô hình cho dịch vụ Sale AI. |
| `GOOGLE_API_KEY` | Khi dùng embeddings | Credential tạo description embeddings. |
| `HM_DAILY_AI_CALLS, HM_AI_DAILY_CEILING` | Theo môi trường | Giới hạn dispatch AI. |
| `HM_SECURE_COOKIES, HM_TRUSTED_PROXIES` | Theo deployment | Cookie HTTPS và danh sách proxy tin cậy. |
| `HM_TENANT_ENFORCEMENT` | Theo deployment | Bật ranh giới tenant sau khi hoàn tất cutover. |
| `HM_MIGRATION_DATABASE_URL, HM_WORKER_DATABASE_URL` | Tenant rollout | Kết nối theo vai trò migration/worker. |
| `HM_IDENTITY_SECRET, HM_IDENTITY_PREVIOUS_SECRETS, HM_API_KEY_SECRET` | Tenant rollout | Mã hóa identity và machine credentials. |
| `HM_COMMERCIAL_MODEL` | Tenant AI | Model đã được policy/budget phê chuẩn. |
| `HM_CHROMA_PATH` | Legacy | Đường dẫn volume tương thích; catalog chính ở PostgreSQL. |
| `HM_TELEMETRY_SECRET, HM_DEPLOYMENT_VERSION` | Theo deployment | Định danh telemetry và phiên bản triển khai. |
| `HM_LANGSMITH_ENABLED, LANGSMITH_API_KEY, LANGSMITH_PROJECT` | Khi xuất LangSmith | Bật exporter và chọn project, key giữ server-side. |
| `LANGSMITH_ENDPOINT, LANGSMITH_WORKSPACE_ID, LANGSMITH_TRACING, LANGCHAIN_TRACING_V2` | Theo tài khoản | Cấu hình exporter và ranh giới sanitized tracing. |
| `CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET, CLOUDINARY_UPLOAD_PRESET, CLOUDINARY_PREFIX` | Khi dùng media | Cấu hình kho ảnh và upload; secret chỉ ở server. |
| `HM_PAYMENT_MODE, HM_CHECKOUT_PROVIDER, HM_CHECKOUT_RECIPIENT` | Khi dùng thanh toán | Cấu hình checkout/đối soát của môi trường. |
| `HM_MAIL_ENABLED, HM_SMTP_HOST, HM_SMTP_PORT, HM_SMTP_USER, HM_SMTP_PASSWORD, HM_MAIL_FROM` | Khi gửi mail | Kênh gửi thông báo và thông tin xác thực SMTP. |
| `HM_PUBLIC_DEFAULT_AGENCY_SLUG, HM_DEMO_LOGIN_ACCOUNTS` | Theo deployment | Phạm vi public mặc định và cấu hình tài khoản demo. |
| `APP_ENV, APP_PORT, APP_HOST` | Theo môi trường | Chế độ và địa chỉ bind ứng dụng. |

#### Khởi chạy bằng Docker Compose (Khuyến nghị)

```bash
# 1. Chuẩn bị biến môi trường
cp .env.example .env
# Đặt HM_POSTGRES_PASSWORD và HM_SALE_AI_TOKEN (secret dùng chung).
# Cấu hình GEMINI_API_KEY cho bộ trích xuất Gemini và GOOGLE_API_KEY cho embeddings.
# Build web với proxy đúng mạng Compose: thêm HM_API_INTERNAL=http://api:8000 vào .env.
# HM_DATABASE_URL cho công cụ chạy trên host phải dùng cổng 5434 của Compose.

# 2. Khởi chạy database và tạo schema dùng chung
docker compose up -d --wait db
docker compose run --rm api python -m src.manage migrate

# 3. Khởi chạy các ứng dụng; nhập dữ liệu qua Admin sau khi kiểm tra
docker compose up -d --wait

# 4. Khởi tạo Admin local (lệnh hỏi mật khẩu, không thay thế tài khoản có sẵn)
docker compose exec api python -m src.manage admin --username admin
```

- **Trang công khai:** [http://localhost:3000](http://localhost:3000); đăng nhập tại `/staff/login`, Sale làm việc tại `/staff/chat`. Admin nhập và kiểm tra kho trước khi publish; không có seed catalog tự động.
- **Backend API qua web proxy:** `http://localhost:3000/api/hm`; Compose không publish cổng API 8000 ra host.
- **API Health qua web:** `GET http://localhost:3000/health`. PostgreSQL trên host: `127.0.0.1:5434`.
- **Tenant deployment:** Compose trên là baseline local với enforcement tắt. Cutover cần migration identity riêng (`tenant-migrate`), runtime roles/RLS, agency route được duyệt, worker và policy/budget/model đã cấp; Provision identity, roles, grants, worker và policy trước khi bật tenant enforcement. Runtime roles phải NOSUPERUSER/NOBYPASSRLS; worker không sở hữu bảng.

#### Chạy Local (Không Docker)

```bash
# 1. Cài đặt môi trường ảo
python -m venv .venv
.venv\Scripts\activate       # Trên Windows
# source .venv/bin/activate  # Trên Linux/macOS

# 2. Cài đặt thư viện phụ thuộc
pip install -r requirements.txt -r requirements-checks.txt

# 3. Chuẩn bị .env, PostgreSQL riêng và schema trước khi chạy ứng dụng
cp .env.example .env
# Đặt HM_DATABASE_URL đúng database/cổng; HM_SALE_AI_INTERNAL=http://127.0.0.1:8100
python -m src.manage migrate
python -m src.manage admin --username admin

# 4. Chạy unit tests rồi Backend server
pytest tests/unit/ -v
uvicorn src.api.main:app --reload --port 8000

# 5. Trong terminal khác: chạy web (Sale AI xem phần Sale AI bên dưới)
npm --prefix web ci
npm --prefix web run dev
```

#### Sale AI — trợ lý gợi ý cho Sale trong trang chat (`sale_ai/`)

Ngoài Agent trích xuất tiêu chí của hệ thống, trang **`/staff/chat`** có thêm **Sale AI**. Đây là một trợ lý
riêng tư: chỉ Sale nhìn thấy, khách không thấy. Sale AI theo dõi cuộc chat với khách và giúp Sale hỏi đúng
câu, tìm đúng căn.

**Sale AI làm gì**

- **Copilot trực tiếp:** Khi admin bật Live Copilot, phân tích tin khách mới qua durable job; frontend gộp các tin liên tiếp và bỏ qua lời xác nhận đơn giản. Gợi ý gồm tóm tắt nhu cầu, phần còn thiếu, mâu thuẫn, câu trả lời tiếp và kiểm tra kho.
- **Theo yêu cầu / Không dùng AI:** Admin chọn chế độ tại `/workspace/ai`. Sale gọi phân tích thủ công khi được phép; tắt AI vẫn có thể đọc kết quả cũ theo quyền hiện hành và chat thủ công.
- **Không hỏi lại thông tin đã biết hoặc khách từ chối cung cấp**; Sale xem xét gợi ý trước khi gửi. Tin Sale không tạo thêm phân tích customer-turn.
- **Tìm căn:** Dùng lại phân tích hiện tại; SQL kiểm tra điều kiện bắt buộc rồi xếp hạng có căn cứ. Trong tenant mode, Find và tìm nới điều kiện không tạo thêm generation/embedding hoặc credit charge.
- **Tìm thăm dò:** Khi thiếu tiêu chí, Sale có thể chủ động xem các phân khúc giá; đây là lựa chọn tham khảo, không khẳng định khớp đầy đủ yêu cầu.
- **Một cột AI riêng ở bên phải:** Hiện gợi ý và kết quả tìm, không có tab/header AI trùng lặp. Sale không quản lý số dư/model/policy; hết allowance vẫn nhắn khách được.

**Nguyên tắc chống bịa số liệu:** mọi con số trong cảnh báo và gợi ý (số căn, mức giá, khu vực) đều do code
tính trên kho thật. LLM chỉ diễn đạt lại, không tự đoán.

**Kiến trúc**

```
/staff/chat (Next.js) ── /api/ai/* ──► main API /api/hm/sale-ai/*
  web/components/SaleAI.jsx            → kiểm tra Sale được giao, mode/policy và input revision
                                       → usage reservation + durable analysis job
  src.worker --jobs-only               → lease + signed authority → sale_ai :8100
  sale_ai/backend/bridge.py             → observed provider extraction / structured retrieval
                                       → PostgreSQL properties + derived property_embeddings
```

- Provider/model được đồng bộ với policy và hạn mức được duyệt trong tenant mode. Khi thiếu key, hết budget hoặc provider gặp sự cố, hệ thống tự động chuyển về chế độ thủ công để Sale tiếp tục tư vấn không gián đoạn.
- Đại lý dùng số dư chung: phân tích trả phí reserve 1 credit, commit khi kết quả hợp lệ; lỗi/manual giải phóng reservation. INTERNAL demo không trừ customer credits nhưng vẫn chịu provider budget hữu hạn.
- Admin, catalog công khai và Sale AI đọc cùng `properties`; không có seed/catalog đồng bộ riêng. `properties` là catalog chính; `property_embeddings` là dữ liệu dẫn xuất. Publication/availability và điều kiện cứng lấy từ facts; logs/receipts có quyền đọc riêng. Trợ lý khách có luồng opt-in riêng; không có scheduler chatbot.

**Chạy local:** service private chạy bên cạnh API 8000 và web 3000. Thiết lập DB/secret khớp API trước khi chạy:

```powershell
python -m venv sale_ai/.venv
sale_ai/.venv/Scripts/python -m pip install -r sale_ai/requirements.txt
Copy-Item sale_ai/.env.example sale_ai/.env
# Trong sale_ai/.env: DATABASE_URL trỏ cùng DB (Compose host: 5434), HM_SALE_AI_TOKEN khớp API.
# Chọn LLM_PROVIDER/MODEL_NAME và key tương ứng; GOOGLE_API_KEY chỉ cho embeddings được phép.
# API local: HM_SALE_AI_INTERNAL=http://127.0.0.1:8100; tenant flag phải nhất quán ở cả hai dịch vụ.
Push-Location sale_ai
.venv/Scripts/python -m uvicorn backend.bridge:app --host 127.0.0.1 --port 8100
Pop-Location
```

Sale AI chạy private trên cổng 8100 với service token khớp API, cùng database và provider/model đã cấu hình.

## API: endpoints và request/response

Web proxy đưa `/api/hm/*` đến FastAPI. Catalog đọc công khai theo phạm vi đại lý; hội thoại cần cookie phiên; routes staff/workspace cần xác thực và quyền tương ứng. Không đặt khóa provider hoặc khóa commercial API trong trình duyệt.

| Method | Endpoint | Request | Response chính |
|---|---|---|---|
| GET | `/health` | Không có body | HTTP 200 khi health handler hoạt động |
| GET | `/api/hm/capabilities` | Không có body | Capabilities của public agency |
| GET | `/api/hm/catalog/projects` | Không có body | Danh sách dự án công khai |
| GET | `/api/hm/catalog/properties` | Query `limit`, `offset`, `budget_max`, `bedrooms` | `items`, `properties`, `total`, `next_offset` |
| GET | `/api/hm/catalog/properties/{unit_id}` | ID căn | Chi tiết căn công khai hoặc 404 |
| POST | `/api/hm/customer/session` | JSON `client_request_id`, `entry_unit_id` đều tùy chọn | HTTP 201, định danh phiên/hội thoại và cookie |
| POST | `/api/hm/conversations/{id}/messages` | JSON `client_message_id`, `text`; cần cookie và Origin hợp lệ | HTTP 201, message đã lưu; lỗi quyền/rate limit trả riêng |

Ví dụ đọc catalog, không tạo hội thoại hoặc gọi AI:

```bash
curl 'http://localhost:3000/api/hm/catalog/properties?limit=1&budget_max=3000000000'
```

Response minh họa rút gọn, không phải số liệu catalog hiện tại; trường khác có thể được trả thêm:

```json
{
  "items": [{"id": "example-unit", "title": "Căn hộ minh họa", "price": 2800000000, "bedrooms": 2}],
  "properties": [{"id": "example-unit", "title": "Căn hộ minh họa", "price": 2800000000, "bedrooms": 2}],
  "total": 1,
  "next_offset": null
}
```

Ví dụ body gửi tin trong phiên đã được cấp, không phải lời gọi public không xác thực:

```json
{"client_message_id": "demo-message-001", "text": "Tôi cần căn 2 phòng ngủ, tối đa 3 tỷ."}
```

Response message rút gọn:

```json
{"id": "example-message", "seq": 1, "sender_role": "CUSTOMER", "kind": "TEXT", "text": "Tôi cần căn 2 phòng ngủ, tối đa 3 tỷ."}
```

Lỗi thông thường có body `{"detail": "..."}` và HTTP 401/403/404/409/422/429 theo tình huống. Ví dụ trên không thay thế xác thực, cookie, Origin checks hoặc tenant scope.


## Tài liệu kỹ thuật

- [Tài liệu kiến trúc hệ thống](docs/architecture.md)
- [Báo cáo đánh giá và kiểm thử](docs/evaluation.md)
