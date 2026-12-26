"""Closed legacy factory: all provider dispatches use ai_ops observed clients."""


def get_llm():
    raise RuntimeError('Legacy LLM factory is disabled; use approved observed provider clients.')
