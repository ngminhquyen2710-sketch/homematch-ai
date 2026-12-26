"""Tach "AI loi ha tang" khoi "AI hieu sai" khi chay eval.

Bao cao ngay 07/10 cho 6.67% vi moi luot goi Gemini deu loi (khong tra ve profile nao), he thong tu
chuyen MANUAL va bo cham tinh la "hieu sai". Module nay:
  - preflight(): goi thu model 1 lan truoc khi chay; loi -> khong chay eval.
  - provider_error_of(state): ca nao loi ha tang -> danh dau ERROR, KHONG tinh vao diem.
"""
from google import genai
from google.genai import types

from src.agent.nodes import describe_provider_error
from src.core.config import settings


def preflight() -> str | None:
    """None neu model dung duoc; nguoc lai tra ve mo ta loi."""
    if settings.tenant_enforcement:
        return "Provider preflight is disabled in tenant deployments; use isolated developer credentials."
    if not settings.gemini_key:
        return "Thiếu GEMINI_API_KEY"
    try:
        client = genai.Client(api_key=settings.gemini_key, http_options=types.HttpOptions(
            timeout=30000, retry_options=types.HttpRetryOptions(attempts=1)))
        client.models.generate_content(
            model=settings.model, contents="Trả lời: ok", config=types.GenerateContentConfig(max_output_tokens=8)
        )
        return None
    except Exception as exc:
        return f"{settings.model}: {describe_provider_error(exc)}"


def provider_error_of(state: dict | None) -> str | None:
    return (state or {}).get("provider_error")


def invalid_run_banner(errors: int, total: int, preflight_error: str | None = None) -> list[str]:
    """Dong canh bao dau bao cao Markdown khi lan chay khong dang tin."""
    if preflight_error:
        return [f"> ⚠ **LẦN CHẠY KHÔNG HỢP LỆ** — model không gọi được trước khi chạy ({preflight_error}). "
                "Không có điểm nào được tính.", ""]
    if errors:
        return [f"> ⚠ **{errors}/{total} ca lỗi hạ tầng khi gọi AI** (không phải AI hiểu sai) — đã loại khỏi điểm. "
                "Kết quả chỉ phản ánh các ca còn lại; nên chạy lại khi nhà cung cấp ổn định.", ""]
    return []
