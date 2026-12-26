from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from ai.schemas import SearchArgs


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    # tham so + ket qua cua lan goi search_properties thanh cong gan nhat
    search_args: SearchArgs
    search_result: dict
    tool_calls_made: int
    # ngan sach / so phong khach noi gan nhat (extractor.latest_customer_facts) — ghi de tham so LLM
    customer_facts: dict
