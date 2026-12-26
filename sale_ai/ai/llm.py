from functools import lru_cache

from config import get_settings

from ai_ops.runtime import ObservedModel


@lru_cache
def get_llm():
    settings = get_settings()

    if settings.llm_provider == "groq":
        # Groq co API tuong thich chuan OpenAI, dung lai ChatOpenAI, chi doi base_url
        from langchain_openai import ChatOpenAI

        return ObservedModel(ChatOpenAI(
            model=settings.model_name,
            api_key=settings.groq_api_key,
            base_url="https://api.groq.com/openai/v1",
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_output_tokens,
            timeout=60,
            max_retries=0,
        ), settings.llm_provider, settings.model_name)

    if settings.llm_provider == "mistral":
        from langchain_mistralai import ChatMistralAI

        return ObservedModel(ChatMistralAI(
            model=settings.model_name,
            api_key=settings.mistral_api_key,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_output_tokens,
            timeout=60,
            max_retries=0,
        ), settings.llm_provider, settings.model_name)

    from langchain_openai import ChatOpenAI

    return ObservedModel(ChatOpenAI(
        model=settings.model_name,
        api_key=settings.openai_api_key,
        temperature=settings.llm_temperature,
        max_tokens=settings.llm_max_output_tokens,
        timeout=60,
        max_retries=0,
    ), settings.llm_provider, settings.model_name)


def llm_available() -> bool:
    """LLM chi dung duoc khi provider ho tro tool calling qua LangChain va co API key.

    Gemini khong con dung cho chat (client REST tu viet khong ho tro tool calling) -> fallback rule-based.
    GOOGLE_API_KEY van duoc dung cho embedding (ai/embeddings.py).
    """
    settings = get_settings()
    if settings.llm_provider == "groq":
        return bool(settings.groq_api_key.strip())
    if settings.llm_provider == "gemini":
        return False
    if settings.llm_provider == "mistral":
        return bool(settings.mistral_api_key.strip())
    return bool(settings.openai_api_key.strip())
