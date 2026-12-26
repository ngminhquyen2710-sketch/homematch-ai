from langgraph.graph import END, START, StateGraph

from ai_ops.runtime import ObservedGraph, traced
from src.agent.nodes import (
    classify_node,
    extract_node,
    fallback_manual_node,
    finance_node,
    match_node,
    reject_node,
)
from src.agent.state import ExtractionState


def route_after_classify(state: ExtractionState) -> str:
    """Điều hướng có điều kiện sau bước phân loại và kiểm tra guardrail."""
    intent = state.get("intent")
    if intent == "REJECT" or state.get("guardrail_triggered"):
        return "reject"
    if intent == "MANUAL" or state.get("mode") == "MANUAL":
        return "manual"
    return "extract"


def route_after_extract(state: ExtractionState) -> str:
    """Điều hướng có điều kiện sau bước trích xuất tiêu chí."""
    mode = state.get("mode")
    if mode == "MANUAL" or not state.get("profile"):
        return "manual"

    profile = state.get("profile") or {}
    # Nếu có tiêu chí tìm kiếm cơ bản (ngân sách, số phòng ngủ, hoặc dự án), tiến hành đối sánh kho
    if profile.get("budget") or profile.get("bedrooms") or profile.get("project_ids"):
        return "match"
    return "end"


def route_after_match(state: ExtractionState) -> str:
    """Điều hướng có điều kiện sau bước đối sánh kho căn."""
    profile = state.get("profile") or {}
    if state.get("error") or state.get("mode") == "DEGRADED" or not state.get("candidates"):
        return "end"
    # Nếu khách có nhu cầu tính toán phương án vay vốn
    if profile.get("loan_requested"):
        return "finance"
    return "end"


def build_extractor():
    """Xây dựng đồ thị LangGraph với đầy đủ các nhánh điều kiện (Conditional Edges)."""
    graph = StateGraph(ExtractionState)

    # 1. Khai báo các nodes
    graph.add_node("classify", traced('node.classify', 'main-api')(classify_node))
    graph.add_node("extract", traced('node.extract', 'main-api')(extract_node))
    graph.add_node("match", traced('node.match', 'main-api')(match_node))
    graph.add_node("finance", traced('node.finance', 'main-api')(finance_node))
    graph.add_node("reject", traced('node.reject', 'main-api')(reject_node))
    graph.add_node("manual", traced('node.manual', 'main-api')(fallback_manual_node))

    # 2. Cạnh khởi đầu
    graph.add_edge(START, "classify")

    # 3. Cạnh điều kiện 1: Sau phân loại (classify)
    graph.add_conditional_edges(
        "classify",
        route_after_classify,
        {
            "extract": "extract",
            "reject": "reject",
            "manual": "manual",
        },
    )

    # 4. Cạnh điều kiện 2: Sau trích xuất (extract)
    graph.add_conditional_edges(
        "extract",
        route_after_extract,
        {
            "match": "match",
            "manual": "manual",
            "end": END,
        },
    )

    # 5. Cạnh điều kiện 3: Sau đối sánh (match)
    graph.add_conditional_edges(
        "match",
        route_after_match,
        {
            "finance": "finance",
            "end": END,
        },
    )

    # 6. Các cạnh kết thúc
    graph.add_edge("finance", END)
    graph.add_edge("reject", END)
    graph.add_edge("manual", END)

    return ObservedGraph(graph.compile(), 'housing.extract', 'main-api')


extractor = build_extractor()
agent = extractor
