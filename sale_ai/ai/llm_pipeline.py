from config import get_settings
from langchain_core.messages import HumanMessage, SystemMessage

from ai.extractor import latest_customer_facts, mask_pii, transcript_from_messages
from ai.graph import build_graph
from ai.nodes import MAX_TOOL_CALLS, SYSTEM_PROMPT, content_to_text
from ai.retriever import describe_unit_refs, resolve_unit_refs

_graph = None


def _get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def build_ticket_llm(messages: list[dict]) -> dict:
    # transcript (goc) chi de tra ve cho Sale xem lai — transcript_for_llm (da che SDT/ten) moi
    # la ban duoc gui thuc su ra ngoai cho agent/LLM (Groq).
    transcript = transcript_from_messages(messages)
    refs = resolve_unit_refs(messages)
    transcript_for_llm = mask_pii(transcript, keep=refs["keep"])
    content = f"Hội thoại:\n{transcript_for_llm}"
    if refs["units"] or refs["missing"]:
        # can hoi dich danh duoc hien rieng cho Sale (khong qua bo loc) — LLM chi can nhac toi trong tom tat
        content += ("\n\nCĂN KHÁCH HỎI ĐÍCH DANH (đã tra trong kho, hệ thống hiện riêng cho Sale; "
                    "hãy nhắc tới trong tóm tắt):\n" + describe_unit_refs(refs))
    graph = _get_graph()
    final_state = graph.invoke(
        {
            "messages": [
                SystemMessage(content=SYSTEM_PROMPT),
                HumanMessage(content=content),
            ],
            "tool_calls_made": 0,
            "customer_facts": latest_customer_facts(messages),
        },
        # moi vong agent->tools ton 2 buoc, +1 cho luot tra loi cuoi, du phong them 2
        config={"recursion_limit": 2 * MAX_TOOL_CALLS + 3},
    )

    if "search_args" not in final_state:
        # LLM khong goi duoc tool voi tham so hop le -> de pipeline.py fallback ve rule-based
        raise RuntimeError("LLM không gọi được tool search_properties với tham số hợp lệ")

    args = final_state["search_args"]
    result = final_state["search_result"]

    return {
        "transcript": transcript,
        "criteria": args.criteria().model_dump(),
        "semantic_query": args.semantic_query,
        "explanation": content_to_text(final_state["messages"][-1].content) or None,
        **result,
        "tool_calls_made": final_state.get("tool_calls_made", 0),
        "mode": "llm",
        "model": get_settings().model_name,
    }
