import os
from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    llm_provider: str = "mistral"  # "mistral", "openai", hoac "groq" (can ho tro tool calling)

    openai_api_key: str = ""
    mistral_api_key: str = ""
    google_api_key: str = ""
    groq_api_key: str = ""
    model_name: str = "mistral-small-latest"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_max_output_tokens: int = Field(default=4096, ge=1, le=8192)

    # Key dan vao bien moi truong (Railway, .env) hay dinh dau cach/xuong dong o cuoi -> header HTTP
    # khong hop le, SDK chi bao "Connection error." rat kho doan ra nguyen nhan.
    @field_validator("openai_api_key", "mistral_api_key", "google_api_key", "groq_api_key", "model_name",
                     "llm_provider")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip().strip('"').strip("'").strip()

    # Embedding cho buoc retrieval/RAG — luon dung Gemini (dung GOOGLE_API_KEY), doc lap voi LLM_PROVIDER
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768

    database_url: str = "postgresql+psycopg://hm:hm-local-only@127.0.0.1:5433/hm"

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        cleaned = value.strip().strip('"').strip("'").strip()
        if cleaned.startswith("postgres://"):
            return "postgresql+psycopg://" + cleaned[len("postgres://"):]
        if cleaned.startswith("postgresql://"):
            return "postgresql+psycopg://" + cleaned[len("postgresql://"):]
        return cleaned

    @model_validator(mode="after")
    def _apply_shared_fallbacks(self):
        if not os.environ.get("DATABASE_URL", "").strip() and os.environ.get("HM_DATABASE_URL", "").strip():
            self.database_url = self._normalize_database_url(os.environ["HM_DATABASE_URL"])
        if not self.google_api_key and os.environ.get("GEMINI_API_KEY", "").strip():
            self.google_api_key = self._strip(os.environ["GEMINI_API_KEY"])
        return self

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    backend_base_url: str = "http://localhost:8000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
