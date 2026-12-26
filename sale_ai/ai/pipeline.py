"""
Ghep buoc trich xuat + tim kiem thanh 1 "Ticket tu van" hoan chinh.
Day la ham duy nhat backend can goi.

Co 2 che do:
  - "llm"  : agent LangGraph (ai/llm_pipeline.py) — LLM tu goi tool search_properties (retrieval
             SQL + embedding) roi viet tom tat dua tren ket qua (RAG). Dung khi co API key cua LLM_PROVIDER
  - "rule" : dung regex/tu khoa (khong can API key) — tu dong fallback khi chua co key,
             hoac khi goi LLM bi loi (dung NFR-04 cua PRD: "co co che fallback khi API loi/cham")
"""

import logging

from ai.extractor import extract_criteria, latest_customer_facts, transcript_from_messages
from ai.llm import llm_available
from ai.matcher import find_matches
from ai_ops.runtime import traced

log = logging.getLogger(__name__)


def _build_ticket_rule_based(messages: list[dict]) -> dict:
    transcript = transcript_from_messages(messages)
    criteria = extract_criteria(transcript)
    # extract_criteria doc ca tin cua Sale (Sale hay nhac gia can) -> lay lai gia tri KHACH noi gan nhat
    for key, value in latest_customer_facts(messages).items():
        setattr(criteria, key, value)
    match_result = find_matches(criteria)

    return {
        "transcript": transcript,
        "criteria": criteria.to_dict(),
        "explanation": None,
        "mode": "rule",
        **match_result,
    }


@traced('sale.build_ticket',service='sale-ai')
def build_ticket(messages: list[dict]) -> dict:
    if not llm_available():
        return _build_ticket_rule_based(messages)

    try:
        from ai.llm_pipeline import build_ticket_llm

        return build_ticket_llm(messages)
    except Exception as exc:  # fallback an toan neu OpenAI loi/timeout
        log.warning('ticket_generation_fallback error_category=%s', type(exc).__name__)
        ticket = _build_ticket_rule_based(messages)
        ticket["llm_error"] = type(exc).__name__
        return ticket
