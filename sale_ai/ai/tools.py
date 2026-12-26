"""
Tool duy nhat ma LLM duoc goi: search_properties.

LLM tu doc hoi thoai roi quyet dinh tham so (tieu chi + semantic_query) khi goi tool.
Viec loc/xep hang ben trong tool la code deterministic (ai/retriever.py), LLM khong the
tac dong vao ket qua ngoai viec chon tham so.
"""

import json

from langchain_core.tools import StructuredTool

from ai.retriever import retrieve
from ai.schemas import SearchArgs


def _search(**kwargs) -> str:
    args = SearchArgs.model_validate(kwargs)
    return json.dumps(retrieve(args.criteria(), args.semantic_query), ensure_ascii=False)


search_properties_tool = StructuredTool.from_function(
    func=_search,
    name="search_properties",
    description=(
        "Tìm căn hộ hoặc nhà ở phù hợp trong catalog chung (database). Lọc cứng theo các điều kiện bắt buộc, "
        "sau đó xếp hạng theo tiêu chí ưu tiên và độ phù hợp giữa semantic_query với mô tả căn hộ. "
        "Trả về tối đa 3 căn kèm mô tả, điểm đáp ứng, đánh đổi và thông tin chưa xác minh."
    ),
    args_schema=SearchArgs,
)

TOOLS = [search_properties_tool]
