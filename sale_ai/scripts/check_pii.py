"""Tu kiem tra: PII (SDT/ten) trong 1 hoi thoai THAT co bi che truoc khi gui cho Groq khong.

Doc dung tin nhan that ban da go trong app (/chat, /staff/chat) tu Postgres — khong dung du lieu
gia lap. Mac dinh lay hoi thoai MOI NHAT; co the chi dinh conversation_id neu muon.

Chay:
  docker compose --env-file data/homematch.env exec sale-ai python -m scripts.check_pii
  docker compose --env-file data/homematch.env exec sale-ai python -m scripts.check_pii <conversation_id>
"""
import sys

import ai.copilot as copilot
from db.database import engine
from sqlalchemy import text

conversation_id = sys.argv[1] if len(sys.argv) > 1 else None

with engine.connect() as conn:
    if not conversation_id:
        row = conn.execute(
            text("SELECT id FROM conversations ORDER BY created_at DESC LIMIT 1")
        ).fetchone()
        if not row:
            print("Chưa có cuộc hội thoại nào trong hệ thống. Vào /chat gõ thử vài tin nhắn trước đã.")
            sys.exit(1)
        conversation_id = row[0]

    rows = conn.execute(
        text(
            "SELECT sender_role, text FROM messages "
            "WHERE conversation_id = :cid AND kind = 'TEXT' "
            "AND sender_role IN ('CUSTOMER', 'SALE') ORDER BY seq"
        ),
        {"cid": conversation_id},
    ).fetchall()

if not rows:
    print(f"Hội thoại {conversation_id} chưa có tin nhắn văn bản nào.")
    sys.exit(1)

messages = [{"role": "customer" if r[0] == "CUSTOMER" else "sale", "text": r[1]} for r in rows]

print(f"=== Đang kiểm tra hội thoại: {conversation_id} ({len(messages)} tin nhắn) ===")
print()
print("--- Nội dung GỐC (từ Postgres, đúng những gì bạn đã gõ) ---")
for m in messages:
    print(f"[{m['role']}] {m['text']}")

# Chan lai _invoke_structured de xem CHINH XAC noi dung se gui cho Groq.
captured = []
_orig = copilot._invoke_structured
def spy(schema, system, user):
    captured.append(user)
    return _orig(schema, system, user)
copilot._invoke_structured = spy

result = copilot.analyze_conversation(messages)

print()
print("--- Nội dung THỰC TẾ gửi cho Groq (sau khi che) ---")
print(captured[0] if captured else "(không có lượt gọi LLM nào — có thể đang chạy chế độ rule-based)")

print()
print("=== Kết quả trích xuất tiêu chí (kiểm tra nghiệp vụ có còn đúng) ===")
print(result.get("criteria"))

print()
print("=> Tự đối chiếu 2 khối 'Nội dung GỐC' và 'Nội dung THỰC TẾ gửi cho Groq' ở trên bằng mắt:")
print("   nếu số điện thoại/CCCD bạn gõ vẫn còn nguyên trong khối THỰC TẾ GỬI thì tức là ĐANG LỘ.")
