# Architecture Diagram — HomeMatch

Tài liệu đặc tả kiến trúc trực quan cho hệ thống **HomeMatch**, bao gồm sơ đồ tổng quan hệ thống, quy trình tư vấn và phê duyệt con người (Human-in-the-loop), luồng xử lý của Agent và cấu trúc triển khai container. Tổng quan cập nhật ngày 14/10/2026 theo mã nguồn và hồ sơ triển khai: trợ lý khách opt-in và tư vấn Sale là sản phẩm chính; API/workspace đại lý hỗ trợ quy trình này. Sơ đồ mô tả kiến trúc repository, không chứng nhận mọi tính năng đã rollout lên live.

![Tổng quan HomeMatch với trạng thái LangSmith](../submission/Demo_day/assets/architecture/homematch-overview.svg)

[Sơ đồ ảnh tổng quan](../submission/Demo_day/assets/architecture/homematch-overview.svg). Các Mermaid diagrams dưới đây thể hiện kiến trúc, luồng tư vấn, pipeline và deployment.

---

## 1. System Overview (Tổng quan hệ thống)

```mermaid
graph TB
    subgraph Users[Người dùng]
        Customer([Khách hàng tìm nhà])
        Sale([Chuyên viên tư vấn / Sale])
        Admin([Agency Owner / Admin])
        Operator([Platform Operator / MFA])
        Integrator([Ứng dụng tích hợp / API key])
        Dev([DEV / Diagnostic scope riêng])
    end

    subgraph Frontend[Tầng giao diện - Next.js 16]
        Web[React 19 / CSS và CSS Modules<br/>Chat, Staff, Workspace, Platform, Diagnostics<br/>Port 3000]
    end

    subgraph Backend[Tầng dịch vụ xử lý]
        API[FastAPI Main Backend<br/>Auth, tenant context, RBAC và RLS<br/>Port 8000]
        Policy[Entitlements, AI policy và provider budgets]
        Usage[Usage reservation / Credit settlement]
        Worker[Durable job dispatcher<br/>Lease và completion fence]
        Lifecycle[Lifecycle worker<br/>Notifications và log expiry]
        SaleAI[Private Sale AI Service<br/>Signed authority + service secret<br/>Port 8100]
        Hub[Event Hub: SSE Broadcaster]
    end

    subgraph AgentPipeline[Tầng AI & Matching Tools]
        Extractor[LangGraph Gemini Extractor<br/>Legacy khi tenant enforcement tắt]
        Tools[Deterministic Matching & Ranking Tools]
        Finance[Financial & Loan Calculator]
        Observed[ai_ops: Provider gates, receipts và redacted traces]
    end

    subgraph ExternalAI[Dịch vụ AI bên ngoài]
        LLM[Provider và model được phê chuẩn<br/>Groq / Mistral / OpenAI / Gemini]
        Embedding[Gemini Description Embedding<br/>Chỉ khi model, giá và budget cho phép]
    end

    subgraph DataLayer[Tầng dữ liệu & Lưu trữ]
        DB[(PostgreSQL 17<br/>properties + property_embeddings<br/>Tenant RLS, jobs, credits, receipts và audit)]
        Cloudinary[Cloudinary Media CDN<br/>Ảnh demo và catalog hiện có]
        LangSmith[LangSmith sanitized mirror<br/>Exporter tùy chọn]
    end

    Customer -->|HTTP / SSE| Web
    Sale -->|HTTP / SSE| Web
    Admin --> Web
    Operator --> Web
    Dev --> Web
    Integrator -->|Scoped /api/public/v1| API
    Web -->|Proxy /api/hm và /api/ai qua main API| API

    API --> Hub
    API --> Policy
    API --> Usage
    API --> Tools
    API --> Finance
    API -->|Legacy-only extraction| Extractor
    API --> DB
    Policy --> DB
    Usage -->|Enqueue cùng transaction| DB
    DB -->|Claim scoped jobs| Worker
    Worker -->|Signed operation và lease| SaleAI
    Worker -->|Fenced result và settlement| DB
    Lifecycle --> DB
    SaleAI -->|Tenant-scoped catalog và vectors| DB
    SaleAI --> Observed
    Extractor --> Observed
    Observed --> LLM
    Observed --> Embedding
    Observed -->|Quota attempts, receipts và sanitized spans| DB
    Observed -.->|Opt-in khi đã cấu hình/deploy| LangSmith
    Tools -->|SQL hard constraints / evidence| DB
    Web -->|Tải ảnh trực tiếp| Cloudinary
```

Chroma còn trong dependencies/volume legacy nhưng matching không đọc Chroma. `properties` là catalog duy nhất; `property_embeddings` là dữ liệu mô tả dẫn xuất, không xác nhận giá, availability hoặc tiện ích. Intake/messages thông thường không dispatch provider; customer assistant opt-in là route riêng được agency policy và durable job kiểm soát. Sale có mode Không dùng AI / Theo yêu cầu / Copilot trực tiếp do Owner/Admin cấu hình. Customer AI đã có rollout record; hành vi nhận/chuyển chuyên viên được cập nhật trong handoff revision.

---

## 2. Consultation Flow & Human-in-the-Loop State Machine

Quy trình tư vấn giữ quyền xác nhận/sửa nhu cầu của khách và rà soát của Sale. Sơ đồ dưới mô tả cả hợp đồng xác nhận/nháp/phát hành còn ở backend; `/staff/chat` hiện tập trung Copilot và tìm căn, không còn form tiêu chí/nháp bổ sung. Tin Sale không tạo một lần phân tích mới; thay đổi nhu cầu hoặc inventory làm đề xuất liên quan mất hiệu lực theo phiên bản.

```mermaid
stateDiagram-v2
    [*] --> Chat: Khách gửi nhu cầu / Sale trao đổi
    Chat --> Extracting: AI hỗ trợ Sale theo mode và policy
    Extracting --> Chat: OFF / hết budget / lỗi / cần làm rõ
    Extracting --> Confirming: Hồ sơ nhu cầu có căn cứ
    Confirming --> Chat: Khách sửa tiêu chí
    Confirming --> Matching: Tiêu chí đã xác nhận

    state "Trạng thái Bản nháp (Draft)" as DraftState {
        Matching --> DRAFT: Lọc SQL và tạo tối đa 3 gợi ý
        DRAFT --> EDITABLE: Sale rà soát theo hợp đồng backend
        EDITABLE --> EDITABLE: Chỉnh căn / lời dẫn và kiểm tra điều kiện
        EDITABLE --> STALE: Input hoặc inventory revision thay đổi
        STALE --> Matching: Chuẩn bị lại theo tiêu chí hiện hành
    }

    EDITABLE --> Approved: Sale duyệt / backend kiểm tra phiên bản

    state "Trạng thái Ấn bản (Publication)" as PubState {
        Approved --> CURRENT: Phát hành token riêng cho khách
        CURRENT --> WITHDRAWN: Kho hoặc tiêu chí liên quan đổi
        CURRENT --> SUPERSEDED: Phát hành bản mới
    }

    CURRENT --> Feedback: Khách xem và phản hồi
    Feedback --> Interest: Quan tâm căn cụ thể
    Feedback --> Callback: Yêu cầu Sale liên hệ
    Interest --> Chat: Tiếp tục tư vấn / thống nhất lịch xem
    Callback --> Chat
    WITHDRAWN --> Chat: Cập nhật nhu cầu / chuẩn bị lại
```

Kết quả riêng chỉ hiển thị với token hợp lệ; catalog công khai là luồng khác. Tìm căn từ Copilot không tự phát hành kết quả hoặc tự gửi trả lời khách. Không có trạng thái hệ thống chứng nhận chốt giao dịch/lịch hẹn.

---

## 3. Agent & Matching Pipeline (Chi tiết luồng Agent)

```mermaid
flowchart TD
    A[Hội thoại được giao / Commercial analysis request] --> B[Auth, tenant RLS, input validation và PII masking]
    B --> C{Tenant enforcement?}
    C -->|Có| D[Mode, entitlements, policy, model và finite budget]
    D --> E{Được phép và input còn hiện hành?}
    E -->|Không| Manual[Không dispatch AI / Sale chat thủ công]
    E -->|Có| Reserve[Idempotent usage reservation và durable job]
    Reserve --> Lease[Worker claim: lease và source revision fence]
    Lease --> Private[Private Sale AI: service token và signed authority]
    Private --> Provider[Observed provider dispatch: reserve attempt và persist cost receipt]
    Provider --> Profile[Validate structured criteria và inventory references]
    Profile --> Settle{Kết quả hợp lệ và fence còn hiệu lực?}
    Settle -->|Có| Commit[Persist result và atomic credit commit]
    Settle -->|Không| Release[Release credit reservation / giữ provider cost evidence]
    Commit --> Find[Find dùng lại analysis hiện hành]

    C -->|Không / legacy compatibility| Classify[LangGraph classify]
    Classify --> Route{Guardrail, key và quota?}
    Route -->|Unsafe| Reject[GUARDRAIL_REJECTED / không gọi LLM]
    Route -->|Thiếu key hoặc quota| Manual
    Route -->|Được phép| Extract[Observed Gemini extract và validate Profile]
    Extract --> Ready{Có budget, bedrooms hoặc project_ids?}
    Ready -->|Không| Clarify[Kết thúc extraction / Sale làm rõ nhu cầu]
    Ready -->|Có| Find

    Find --> SQL[SQL eligible: published, AVAILABLE và hard constraints]
    SQL --> Candidates{Có căn hợp lệ?}
    Candidates -->|Không| Blockers[blockers: phân tích nghẽn / không tự nới điều kiện]
    Candidates -->|Có| Evidence[evidence và ranked: matched, tradeoffs, unknown]
    Evidence --> Semantic[Tenant: structured ranking không embedding mới<br/>Legacy: semantic adapter đọc description vectors]
    Semantic --> Loan{Khách yêu cầu vay?}
    Loan -->|Có| Finance[finance: Decimal và giả định minh họa]
    Loan -->|Không| Review[Sale kiểm tra gợi ý trước khi gửi]
    Finance --> Review
    Blockers --> Review
    Clarify --> Review
    Manual --> Review
    Release --> Review
    Review --> Publish[Backend giữ hợp đồng xác nhận / nháp / duyệt / private token]
```

Paid analysis reserve **1 credit** đại lý và commit khi kết quả hợp lệ; lỗi/manual giải phóng reservation. INTERNAL demo không trừ customer credits nhưng vẫn có provider budget hữu hạn. Polling/Find dùng lại analysis; tìm nới điều kiện và định dạng highlights trong tenant mode không gọi provider mới. Indexing tenant là durable job riêng, cần embedding model/price/budget được phê chuẩn. Telemetry được redacted và best effort; provider receipts/credit ledger vẫn giữ khi tắt hoặc dọn logs. Đây là các luồng liên quan, không phải một graph duy nhất: Gemini extractor legacy bị chặn trong tenant mode.

---

## 4. Deployment Architecture (Cấu trúc Container & Mạng)

```mermaid
graph TB
    subgraph Host[Môi trường triển khai / Railway private network]
        subgraph DockerCompose[Docker Compose homematch: baseline local]
            direction TB

            subgraph WebContainer[web: Next.js 16]
                WebSvc[Node 24 Standalone<br/>Cổng nội bộ 3000]
            end

            subgraph ApiContainer[api: FastAPI Main]
                ApiSvc[Python 3.12 / Uvicorn<br/>Cổng nội bộ 8000<br/>User hm / runtime DB role]
            end

            subgraph SaleAiContainer[sale-ai: Private AI]
                SaleAiSvc[Python 3.12 / Uvicorn<br/>Cổng nội bộ 8100<br/>Private computation DB role]
            end

            subgraph DbContainer[db: PostgreSQL 17]
                DbSvc[Postgres 17.11<br/>Nội bộ 5432 / Compose host loopback 5434]
            end

            subgraph Volumes[Lưu trữ bền vững]
                V_DB[(hm-postgres: catalog, vectors và ledgers)]
                V_Chroma[(hm-chroma: legacy, không dùng matching)]
            end
        end

        Dispatch[ai-worker: src.worker --jobs-only<br/>Restricted queue dispatch role]
        Maintenance[Lifecycle worker: src.worker<br/>Maintenance / notification role]
        Migration[Release migration job<br/>Schema-owner connection riêng]
    end

    Internet((Người dùng Internet)) -->|Railway HTTPS public domain| WebSvc
    Local((Máy dev)) -->|127.0.0.1:3000| WebSvc
    Local -->|127.0.0.1:5434| DbSvc
    Local -->|127.0.0.1:8100| SaleAiSvc

    WebSvc -->|Proxy toàn bộ API qua api:8000| ApiSvc
    ApiSvc -->|Authenticated private adapter khi cần| SaleAiSvc
    ApiSvc -->|Runtime context + RLS| DbSvc
    SaleAiSvc -->|Scoped catalog và vectors| DbSvc
    Dispatch -->|Claim và fenced settlement| DbSvc
    Dispatch -->|Signed authority + lease| SaleAiSvc
    Maintenance -->|Bounded lifecycle và log expiry| DbSvc
    Migration -->|tenant-migrate / reviewed grants| DbSvc

    DbSvc --- V_DB
    ApiSvc --- V_Chroma
```

Compose hiện khai báo db/api/sale-ai/web và profile `checks`; không tự tạo dispatcher/lifecycle worker hay tenant provisioning. Railway chỉ cần public domain cho web; API/AI/DB/worker dùng mạng riêng, không publish API 8000 từ Compose. Runtime roles không sở hữu bảng hoặc bypass RLS. `--jobs-only` không chạy maintenance/log expiry; lifecycle worker chạy riêng với quyền thích hợp. Volume Chroma có thể giữ từ deployment cũ.

---

## 5. Component Details (Bảng chi tiết thành phần)

| Thành phần | Công nghệ | Cổng | Vai trò & Trách nhiệm chính |
|---|---|---|---|
| **Frontend** | React 19 / Next.js 16 / CSS và CSS Modules | `3000` | Trang chủ/chat khách, catalog, kết quả riêng, staff, agency workspace, platform và DEV shells; SSE và proxy qua main API. |
| **Backend API** | FastAPI / Python 3.12 / Pydantic V2 | `8000` | Phiên HttpOnly, Origin/rate limits, membership, tenant RLS, consultation/publication, public API, billing và AI policy/usage admission. |
| **Sale AI Copilot** | FastAPI / LangChain / Provider được duyệt | `8100` | Private adapter trích xuất nhu cầu/gợi ý cho Sale; shared PostgreSQL catalog; signed authority, source revision và lease trong tenant mode. |
| **LangGraph Agent** | LangGraph / Google GenAI SDK | Cục bộ | Legacy graph classify → extract → match → finance với reject/manual và nhánh chưa đủ tiêu chí; Gemini extraction không được dùng làm bypass tenant usage. |
| **Matching Tools** | Python / psycopg SQL / Decimal | Cục bộ | Điều kiện bắt buộc, bằng chứng/xếp hạng, no-match diagnostics và khoản vay minh họa; free tenant Find không dispatch provider. |
| **Database** | PostgreSQL 17.11 | `5432` / host local `5434` | Catalog `properties`, projects, tenant identity/memberships, durable jobs, credits, provider receipts, audit và redacted traces; schema đến migration 63. |
| **Vector Store** | PostgreSQL `property_embeddings` / Gemini embedding | Cùng DB | Vectors mô tả dẫn xuất dùng chung, có source hash/version và tenant authority; Chroma không còn là matching store. |
| **Media CDN** | Cloudinary | HTTPS | Ảnh căn hộ/dự án qua asset verification và CDN hiện có; commercial API subscriptions không cấp media hosting/quota. |
| **Job Dispatcher** | Python `src.worker --jobs-only` | Không public | Claim job, kiểm tra quyền/policy/budget, ký request private AI, gia hạn lease và fenced completion; DB role riêng hạn chế. |
| **Lifecycle Worker** | Python `src.worker` / notification service | Không public | Notification delivery và bounded lifecycle/log expiry; không gộp quyền global maintenance vào jobs-only role. |
| **AI Operations** | Shared `ai_ops` / PostgreSQL | Qua API theo role | Observed provider calls, finite budgets, independent cost receipts và sanitized traces; Owner/Admin quản lý agency, OPERATOR có MFA/scope, DEV có diagnostic scope riêng. |


## 6. Giao diện, authority và state

### Giao diện và navigation

Routes màn hình dưới đây giải thích cấu trúc trải nghiệm; chúng không phải API JSON. Chuyển trang không tự cấp role/scope. Buyer agency links và các trang global/staff có audience riêng.

| Route UI | Trách nhiệm / quyền |
|---|---|
| `/about` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/agencies/{slug}/about` | Buyer route theo agency slug; tenant/public audience giữ xuyên catalog/chat. |
| `/agencies/{slug}/chat` | Buyer route theo agency slug; tenant/public audience giữ xuyên catalog/chat. |
| `/agencies/{slug}/homes/{id}` | Buyer route theo agency slug; tenant/public audience giữ xuyên catalog/chat. |
| `/agencies/{slug}/homes` | Buyer route theo agency slug; tenant/public audience giữ xuyên catalog/chat. |
| `/agencies/{slug}` | Buyer route theo agency slug; tenant/public audience giữ xuyên catalog/chat. |
| `/agency/about` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/agency` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/chat` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/demo/explore` | Demo/payment experience, có state và quyền nghiệp vụ ở API. |
| `/demo` | Demo/payment experience, có state và quyền nghiệp vụ ở API. |
| `/demo/payment` | Demo/payment experience, có state và quyền nghiệp vụ ở API. |
| `/dev/ai-logs` | DEV diagnostic scope riêng; không phải business access mặc định. |
| `/developers/{slug}` | DEV diagnostic scope riêng; không phải business access mặc định. |
| `/developers` | DEV diagnostic scope riêng; không phải business access mặc định. |
| `/docs/{slug}` | Guide tích hợp và API trên giao diện web. |
| `/docs` | Guide tích hợp và API trên giao diện web. |
| `/for-agencies` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/homes/{id}` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/homes` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/onboarding` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/payment/scan` | Demo/payment experience, có state và quyền nghiệp vụ ở API. |
| `/platform/ai` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/ai/settings` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/audit` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/identities` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/login` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/maintenance` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/operations` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/settings` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/tenants/{id}/{section}` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/tenants/{id}` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/tenants/new` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/platform/tenants` | Platform/operator; login, tenants, identities, policy, support, reports và maintenance theo grant/MFA. |
| `/pricing` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/privacy` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/result` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/sale` | Bề mặt public/buyer: khám phá catalog, chat, kết quả, privacy hoặc giới thiệu dịch vụ. |
| `/staff/accept` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/accounts` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/ai-assistant` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/audit` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/chat` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/consultations/{id}/history` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/consultations` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/login` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/owner-claim` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/projects` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/properties` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/recovery` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/reset` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/units` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/staff/usage` | Staff/Sale/Admin; identity, chat, inventory, consultation history, AI controls và audit theo quyền. |
| `/workspace/ai` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace/billing` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace/keys` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace/offboarding` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace/select` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace/support` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |
| `/workspace/team` | Agency workspace; member selection, AI, keys, billing/team/support/offboarding theo capability. |

### Các ranh giới

| Ranh giới | Trách nhiệm | Nguồn sự thật |
|---|---|---|
| Browser → API | Origin/write guard, cookie/buyer credential, tenant host/slug/session; validate DTO. | Identity/session/membership/public-route state trong DB. |
| Integrator → public-v1 | Bearer key, scopes, limits, idempotency; cấm dùng browser Origin để gọi machine API. | API credential và accepted operation/version. |
| API → worker | Reserve credit và enqueue transactionally; outbox/slots/lease. | Usage ledger và durable jobs. |
| Worker → private AI | Service secret, signed actor/body, lease, policy/price/budget gate. | Accepted reservation, current authority và provider receipts. |
| AI → matching | Structured criteria; hard filter trước ranking; unknown không được đổi thành fact. | properties facts/version/availability. |
| Review → buyer | Private draft, human review, version fence và persisted publication/message. | Approved snapshot và conversation timeline. |
| Logs → diagnostics | Sanitized attributes và role/scoped access; export tùy chọn. | Financial ledger/receipts vẫn độc lập với log retention. |

### Luồng tư vấn và AI

1. Khách nêu nhu cầu trong hội thoại; server lưu messages và sequence. Credentials gắn session/conversation/tenant có expiry và quyền.
2. Khách có thể gửi specialist request hoặc dùng customer assistant opt-in. Request attention khác với Sale đã claim/assigned; trạng thái ảnh hưởng admission mới.
3. Sale analysis/copilot nhận snapshot customer turns, input revision và policy. OFF/MANUAL/LIVE không được hiểu thành luôn gọi model khi polling.
4. Analysis tenant reserve/queue; worker private extraction ghi outcome/provider receipts. Lỗi/manual không được settle như successful paid analysis.
5. Find dùng analysis hợp lệ; deterministic matching kiểm tra published/unarchived/AVAILABLE và hard constraints rồi rank preferences. No-match, exploratory và relaxed là ba ý nghĩa riêng.
6. Sale chuẩn bị/review và gửi publication/message. Backend kiểm tra quyền, tiêu chí/kho, state và các source versions; buyer readback là persisted output, không chỉ local UI state.
7. Khi khách sửa nhu cầu, giữ thông tin còn đúng và cập nhật revision; proposal/snapshot không được phát hành lại như current nếu revision không phù hợp.

```mermaid
sequenceDiagram
    actor C as Khách
    actor S as Sale
    participant A as API
    participant D as PostgreSQL
    participant W as Worker
    participant P as Private AI
    C->>A: Message / thay đổi nhu cầu
    A->>D: Persist message, sequence, revision
    S->>A: Analysis theo mode và quyền
    A->>D: Reserve + enqueue job/outbox
    W->>D: Claim lease, read accepted input
    W->>P: Signed body + authority
    P->>D: Check policy/budget, receipts
    P-->>W: Structured result / outcome
    W->>D: Fenced persist + settlement
    S->>A: Find, review, gửi gợi ý
    A->>D: Check revision + publication/message
    A-->>C: SSE / readback
```

### LangGraph, retrieval và finance

LangGraph compatibility có classify/reject/manual/extract/match/finance và conditional routing. Tenant AI chạy durable job/private service, nên LangGraph diagram không thay thế toàn bộ architecture. Semantic description vectors nằm trong property_embeddings; Chroma path là compatibility configuration. Query results giữ structured facts/source versions. Tài chính dùng Decimal/annuity với vốn tự có, principal, lãi suất và kỳ hạn; không tạo quyết định ngân hàng.

### State và authority

| Đối tượng | States / quy tắc |
|---|---|
| Conversation | OPEN/CLOSED và assignment; closed/credential/state checks ảnh hưởng reads/writes/AI admission. |
| Criteria | Proposal/extracted state khác với confirmed requirements; revisions bảo vệ correction. |
| Recommendation | Draft/review/publication giữ snapshot; approval không phải client flag. |
| Job | QUEUED/RUNNING/SUCCEEDED/FAILED/CANCELLED/UNKNOWN; lease/version cho phép fenced completion. |
| Usage operation | RESERVED/UNKNOWN/COMMITTED/RELEASED; kết quả và trạng thái quyết định settle/release. |
| Property | Published/archived độc lập availability UNKNOWN/AVAILABLE/HELD/SOLD; matching cần đủ cả visibility và availability. |
| Identity / tenant | State/session/control/member versions được kiểm tra; owner/operator/support/dev scopes có audience riêng. |

### Kiểm soát chi phí, lỗi và dữ liệu

Một tenant analysis operation thường reserve 1 credit; model attempts và provider monetary budgets là các lớp khác. Retry tính thành dispatch attempt có gate riêng. Không đủ key/model/price/policy/budget thì không được tạo false success. Credits/history và provider receipts không bị xóa chỉ vì log retention hết hạn. Exception UI không lộ secrets; member/session/key authority được kiểm tra server-side và trong RLS/SQL functions.


[API đầy đủ](../submission/Demo_day/api-documents.md) · [PRD](../submission/Demo_day/HomeMatch_PRD.md).

## Lược đồ dữ liệu và ERD

Lược đồ dưới đây mô tả các bảng và quan hệ phục vụ luồng tư vấn, tenant và công việc AI. Nguồn định nghĩa là [schema nền](../src/core/schema.sql) và [migrations 002–063](../src/core/migrations); kiểu dữ liệu và constraints được bổ sung theo thứ tự migration. `properties` là tên hiện hành của bảng `units`; những cột lịch sử mang tên `unit_id` vẫn tham chiếu catalog này.

### ERD — nhu cầu, kho và đề xuất

```mermaid
erDiagram
    tenants ||--o{ memberships : tenant_id
    users ||--o{ memberships : user_id
    tenants ||--o{ properties : tenant_id
    projects o|--o{ properties : project_id
    properties ||--o{ property_embeddings : property_id
    tenants ||--o{ customer_sessions : tenant_id
    customer_sessions ||--o{ requirements : session_id
    customer_sessions ||--o| tickets : session_id
    customer_sessions ||--o{ conversations : session_id
    tickets ||--o{ conversations : ticket_id
    conversations ||--o{ messages : conversation_id
    conversations ||--o{ criteria_proposals : conversation_id
    conversations ||--o{ assistant_runs : conversation_id
    assistant_runs ||--o| recommendation_drafts : run_id
    tickets ||--o{ recommendation_drafts : ticket_id
    recommendation_drafts ||--o| recommendation_publications : draft_id
    conversations ||--o{ recommendation_publications : conversation_id
    tickets ||--o{ recommendation_items : ticket_id
    properties ||--o{ recommendation_items : unit_id
    recommendation_items ||--o| financial_scenarios : ticket_id_unit_id
    conversations ||--o{ conversation_events : conversation_id
```

### Từ điển dữ liệu chính

Các bảng nghiệp vụ có `tenant_id uuid` được phân vùng quyền theo đại lý; khóa ngoại kết hợp tenant được bổ sung trong migrations tenant. Bảng dưới liệt kê các cột quyết định hợp đồng nghiệp vụ.

| Bảng | Khóa và cột chính | Quan hệ / ràng buộc |
|---|---|---|
| `tenants` | `id uuid` PK; `slug text` UNIQUE; `name`, `environment`, `state`, `inventory_version`, `parent_production_tenant_id` | Môi trường PRODUCTION/SANDBOX; version kho dương; sandbox có thể gắn tenant production cha. |
| `users` | `id uuid` PK; `legacy_sale_id`, `verified_email`, `password_hash`, `state`, `session_version` | Email chuẩn hóa lower/trim và UNIQUE; liên kết identity với `sales` tương thích. |
| `memberships` | `id uuid` PK; `tenant_id`, `user_id`, `role`, `state`, `version`; quyền billing/key/sales | UNIQUE `(tenant_id,user_id)` và `(tenant_id,id)`; role OWNER/ADMIN/SALE. |
| `projects` | `id text` PK; `name`, `district`, `developer`, `legal_status`, `description` | Một dự án có nhiều properties; property có thể đứng độc lập. |
| `properties` | `id text` PK; `project_id text` nullable; `property_type`, `title`, `city`, `district`, `address`; `price bigint`, `area numeric(8,2)`, `bedrooms`, `floor`, `storeys`; `availability`, `version`, `published`, `archived` | Giá/diện tích dương; phòng ngủ 0–30 hoặc null; type APARTMENT/HOUSE; availability UNKNOWN/AVAILABLE/HELD/SOLD; không đồng thời published và archived. |
| `properties` — nguồn | `source_provider`, `source_listing_id`, `source_payload jsonb`, `verified_info jsonb`, `unverified_info jsonb`; `source_verified_at`, `source_verified_by`, `source_verified_version`, `source_verification_note` | Cặp source cùng null hoặc cùng có; cặp source UNIQUE. Xác minh gắn version nguồn và người kiểm tra. |
| `property_embeddings` | PK `(property_id,model)`; `text_hash text`, `vector jsonb`, `tenant_id` | FK property, cascade khi xóa property. Vector là dữ liệu dẫn xuất; model/hash hỗ trợ nhận diện embedding tương ứng. |
| `customer_sessions` | `id text` PK; `origin`, `intake`, `pending jsonb`, `revision`, `extraction_rounds`, `public_hash`, `public_expires`, `enquiry_reference` | Gốc của hồ sơ nhu cầu và cuộc tư vấn; public hash UNIQUE. |
| `requirements` | PK `(session_id,version)`; `profile jsonb`, `confirmed_by`, `customer_confirmed`, `confirmation_note`, `confirmed_at`, `confirmation_kind`, `confirmation_source`, `agreement_at` | Xác nhận BUYER_IN_APP hoặc SALE_EXTERNAL có nguồn và thời điểm; dữ liệu LEGACY_RECORDED giữ provenance lịch sử. |
| `tickets` | `id text` PK; `session_id` UNIQUE; `assigned_sale`, `state`, `version`, `requirement_version`, `inventory_version`, `publication jsonb`, `consultation_outdated_reason` | FK `(session_id,requirement_version)` đến requirements; assignment chỉ Sale phụ trách. |
| `conversations` | `id text` PK; `session_id`, `ticket_id`, `status`, `responder_mode`, `responder_version`, `version`, `last_message_seq`, `entry_unit_id`; `last_activity_at`, `sale_read_positions jsonb`, `sale_search_snapshot jsonb` | OPEN/CLOSED; liên kết session/ticket; cursor và snapshot riêng cho Sale. |
| `messages` | `id text` PK; `conversation_id`, `seq`, `sender_role`, `sender_sale_id`, `kind`, `text`, `payload jsonb`, `client_message_id`, `created_at` | UNIQUE `(conversation_id,seq)`; role CUSTOMER/SALE/ASSISTANT/SYSTEM; timeline theo sequence. |
| `criteria_proposals` | `id text` PK; `conversation_id`, `version`, `profile jsonb`, `source_message_seq`, `status`, `created_by_sale_id` | Proposal PENDING/CONFIRMED/SUPERSEDED; giữ mốc hội thoại làm đầu vào. |
| `assistant_runs` | `id text` PK; `conversation_id`, `requested_by_sale_id`, `state`, `phase`, `requirement_version`, `inventory_version`, `input_message_seq`, `ticket_version`, `idempotency_key`, `error_code` | Idempotency key UNIQUE; QUEUED/RUNNING/SUCCEEDED/FAILED/STALE. |
| `recommendation_drafts` | `id text` PK; `run_id` UNIQUE; `ticket_id`, `version`, `status`, `requirement_version`, `inventory_version`, `items jsonb`, `introduction`, `edit_reason`, `ai_original_items jsonb` | Mỗi run có tối đa một draft; EDITABLE/SENT/STALE; lưu nội dung trước/sau Sale chỉnh. |
| `recommendation_publications` | `id text` PK; `conversation_id`, `draft_id` UNIQUE; `draft_version`, `approved_by_sale_id`, `requirement_version`, `inventory_version`, `snapshot jsonb`, `status` | Snapshot đã duyệt; CURRENT/SUPERSEDED/WITHDRAWN; FK draft và người duyệt. |
| `recommendation_items` | PK `(ticket_id,unit_id)`; `unit_version`, `original_rank`, `sale_rank`, `evidence jsonb` | FK property; rank Sale 1–3 và UNIQUE theo ticket. |
| `financial_scenarios` | PK `(ticket_id,unit_id)`; `result jsonb` | FK kết hợp đến recommendation item; lưu kết quả tính toán minh họa. |
| `conversation_events` | `id bigserial` PK; `conversation_id`, `audience`, `type`, `resource_id`, `payload jsonb` | Audience PUBLIC/SALE; replay sự kiện theo conversation và ID. |
| `feedback` | `id text` PK; `ticket_id`, `unit_id`, `kind`, `message`, `phone`; `conversation_id`, `message_id`, `consent_at`, `consent_purpose`, `assigned_sale`, `completed_at` | INTEREST/QUESTION/CALLBACK; message_id UNIQUE; lưu đồng ý cho callback. |

Nguồn đối chiếu: [hội thoại và publication](../src/core/migrations/002_conversations.sql), [catalog chuẩn](../src/core/migrations/006_canonical_properties.sql), [tenant](../src/core/migrations/010_tenant_foundation.sql), [inbox snapshot](../src/core/migrations/040_sales_inbox_match_snapshots.sql), [xác nhận nhu cầu](../src/core/migrations/043_consultation_workflow.sql), [freshness](../src/core/migrations/052_inventory_freshness.sql).

### ERD — công việc AI và sổ sử dụng

```mermaid
erDiagram
    tenants ||--o{ jobs : tenant_id
    jobs ||--o| job_outbox : job_id
    jobs ||--o| job_dispatch_directory : job_id
    tenants ||--o| job_tenant_slots : tenant_id
    jobs ||--o| usage_operations : job_id
    usage_input_revisions ||--o{ usage_operations : tenant_resource_key
    usage_grants o|--o{ usage_operations : grant_id
    conversations o|--o{ usage_operations : conversation_id
    usage_operations ||--o{ usage_credit_entries : operation_id
    usage_operations ||--o| usage_outputs : operation_id
    jobs ||--o{ usage_credit_entries : job_id
    ai_quota_attempts ||--o| provider_cost_attempts : id
    ai_traces ||--o{ ai_spans : trace_id
```

| Bảng | Khóa và nội dung | Quy tắc |
|---|---|---|
| `jobs` | UUID PK; tenant/kind/actor và authority versions; `dedup_key`, payload/authority/result mã hóa; state, attempts, deadline | UNIQUE `(tenant_id,kind,dedup_key)`; ANALYSIS/INDEX; QUEUED/RUNNING/SUCCEEDED/FAILED/CANCELLED/UNKNOWN. |
| `job_outbox` | UUID PK; tenant, job ID UNIQUE, thời điểm tạo | FK `(tenant_id,job_id)`; nhận việc theo transaction đã chấp nhận. |
| `job_dispatch_directory` | job ID PK/FK; tenant, kind, inventory version, state, available_at, lease_until, lease_digest, fence | Chỉ chứa thông tin điều phối; fence/lease ngăn worker hết hạn ghi kết quả. |
| `usage_grants` | UUID PK; tenant, kind, entitlement, source reference, số actions, thời hạn | TERM/TOP_UP; actions dương; source reference duy nhất trong tenant. |
| `usage_input_revisions` | PK `(tenant_id,resource_key)`; revision dương, input digest | Định danh phiên bản đầu vào của operation. |
| `usage_operations` | UUID PK; job UNIQUE; tenant/resource/conversation, input revision/digest, fingerprint, actor, payer, grant, model/prompt versions, state/deadlines | Fingerprint UNIQUE theo tenant; RESERVED/UNKNOWN/COMMITTED/RELEASED; số action 0 hoặc 1 theo payer. |
| `usage_credit_entries` | UUID PK; tenant/job/grant/operation; type RESERVE/COMMIT/RELEASE | UNIQUE `(operation_id,type)`; entry gắn một action; FK tenant bảo vệ liên kết. |
| `usage_outputs` | operation ID PK; tenant/job; encrypted_result | Một output cho operation; FK operation và job. |
| `ai_quota_attempts` | text PK; day/service/trace/model/settings version; state, token counts, timestamps | DISPATCHED/SUCCEEDED/FAILED/UNKNOWN; theo dõi từng attempt. |
| `provider_cost_attempts` | Attempt gắn entitlement, provider budget và bằng chứng chi phí | Sổ provider độc lập với credit khách; migrations 020–021 quy định quyền và liên kết. |
| `ai_traces` | text PK; service/operation/conversation, environment/deployment, outcome, timestamps, duration, error category, attributes | Trace vận hành; metadata được làm sạch trước khi export. |
| `ai_spans` | text PK; trace FK, parent_id, service/operation, timestamps/duration/outcome, attributes | Cây bước xử lý; cascade theo trace. |

Nguồn: [durable jobs](../src/core/migrations/018_durable_jobs.sql), [provider cost](../src/core/migrations/020_provider_cost_evidence.sql), [usage ledger](../src/core/migrations/021_customer_usage_ledger.sql), [AI records](../src/core/migrations/009_ai_operations.sql).

### Index, RLS và vòng đời dữ liệu

- Catalog có index loại/visibility, `(city,district)` và giá. Timeline có index `(conversation_id,seq)`; event replay dùng `(conversation_id,id)`; inbox có index hoạt động gần nhất và tin CUSTOMER.
- Dispatcher có index `(state,available_at,lease_until)`; quota có index theo ngày; traces theo thời gian, spans theo trace và thời gian.
- Migrations [011](../src/core/migrations/011_tenant_row_security.sql) và [012](../src/core/migrations/012_tenant_business_binding.sql) thiết lập tenant boundary và quyền nghiệp vụ. Các migrations tiếp theo bổ sung policy cho identity, worker, API, public route và platform; runtime dùng authority hiện hành của từng luồng.
- Xóa session/conversation có quan hệ cascade cho dữ liệu con được định nghĩa tương ứng. Retention logs và lifecycle/offboarding có quy trình riêng; sổ credits và bằng chứng chi phí được xử lý theo authority riêng của chúng.
- Nhóm bảng mở rộng gồm media/import, API credentials, entitlement/subscription, lifecycle/notifications và reporting. [Migrations](../src/core/migrations) là nguồn đối chiếu DDL đầy đủ theo phiên bản; [API documents](../submission/Demo_day/api-documents.md) mô tả hợp đồng truy cập.
