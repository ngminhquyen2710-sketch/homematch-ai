"""
Agent tool calling:

    agent ──(co tool_calls)──► tools ──► agent ──(khong con tool_calls)──► END

- agent : LLM doc hoi thoai, tu quyet dinh tham so va goi tool search_properties;
          sau khi co ket qua thi viet tom tat cho Sale dua tren tai lieu tra ve (RAG)
- tools : chay search_properties (retrieval deterministic trong ai/retriever.py)
"""

from langgraph.graph import END, StateGraph

from ai.nodes import agent_node, route_after_agent, tools_node
from ai.state import AgentState
from ai_ops.runtime import traced


def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("agent", traced('node.agent', 'sale-ai')(agent_node))
    graph.add_node("tools", traced('node.tools', 'sale-ai')(tools_node))

    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "end": END})
    graph.add_edge("tools", "agent")

    return graph.compile()
