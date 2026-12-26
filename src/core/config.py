import ipaddress
import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _normalize_url(value: str) -> str:
    cleaned = value.strip().rstrip("/")
    if cleaned and "://" not in cleaned and "." in cleaned:
        return "https://" + cleaned
    return cleaned


@dataclass(frozen=True)
class Settings:
    app_name: str = "HomeMatch"
    sale_ai_url: str = _normalize_url(os.getenv("HM_SALE_AI_INTERNAL", "http://sale-ai:8100"))
    sale_ai_token: str = os.getenv("HM_SALE_AI_TOKEN", "")
    app_env: str = os.getenv("APP_ENV", "production")
    database_url: str = os.getenv(
        "HM_DATABASE_URL", "postgresql://hm@127.0.0.1:5433/hm"
    )
    worker_database_url: str = os.getenv("HM_WORKER_DATABASE_URL", "")
    migration_database_url: str = os.getenv("HM_MIGRATION_DATABASE_URL", "")
    tenant_enforcement: bool = os.getenv("HM_TENANT_ENFORCEMENT", "false").lower() == "true"
    # Exactly three operator-selected existing accounts; blank disables public login.
    demo_login_accounts: str = os.getenv('HM_DEMO_LOGIN_ACCOUNTS', '')
    identity_secret: str = os.getenv('HM_IDENTITY_SECRET', '')
    identity_previous_secrets: str = os.getenv('HM_IDENTITY_PREVIOUS_SECRETS', '')
    api_key_secret: str = os.getenv('HM_API_KEY_SECRET', '')
    payment_mode: str = os.getenv('HM_PAYMENT_MODE', 'manual_bank')
    smtp_host: str = os.getenv('HM_SMTP_HOST', '')
    smtp_port: int = int(os.getenv('HM_SMTP_PORT', '587'))
    smtp_user: str = os.getenv('HM_SMTP_USER', '')
    smtp_password: str = os.getenv('HM_SMTP_PASSWORD', '')
    mail_from: str = os.getenv('HM_MAIL_FROM', '')
    mail_enabled: bool = os.getenv('HM_MAIL_ENABLED', 'false').lower() == 'true'
    origin: str = ",".join(_normalize_url(item) for item in os.getenv("HM_ORIGIN", "http://localhost:3000").split(",") if item.strip())
    secure: bool = os.getenv("HM_SECURE_COOKIES", "false").lower() == "true"
    gemini_key: str = os.getenv("GEMINI_API_KEY", "")
    commercial_model: str = os.getenv("HM_COMMERCIAL_MODEL", "mistral-small-latest")
    model: str = os.getenv("HM_GEMINI_MODEL", "gemini-3.1-flash-lite")
    # model du phong cho luot thu lai khi model chinh loi ha tang (503 qua tai, 504 het han...);
    # de trong = thu lai bang chinh model chinh
    fallback_model: str = os.getenv("HM_GEMINI_FALLBACK_MODEL", "gemini-3-flash-preview")
    embedding: str = "gemini-embedding-001"
    chroma_path: str = os.getenv("HM_CHROMA_PATH", "/data/chroma")
    daily_calls: int = int(os.getenv("HM_DAILY_AI_CALLS", "100"))
    ai_daily_ceiling: int = int(os.getenv('HM_AI_DAILY_CEILING', '10000'))
    customer_ai_enabled: bool = os.getenv("HM_CUSTOMER_AI_ENABLED", "false").lower() == "true"
    consultation_workflow_enabled: bool = os.getenv('HM_CONSULTATION_WORKFLOW_ENABLED', 'false').lower() == 'true'
    consultation_link_max_days: int = int(os.getenv('HM_CONSULTATION_LINK_MAX_DAYS', '0'))
    sales_phone: str | None = os.getenv("HM_SALES_PHONE", None)
    max_sse_connections: int = int(os.getenv("HM_MAX_SSE_CONNECTIONS", "200"))
    trusted_proxies: str = os.getenv("HM_TRUSTED_PROXIES", "")
    trusted_proxy_hosts: str = os.getenv("HM_TRUSTED_PROXY_HOSTS", "")
    public_host_routing: bool = os.getenv("HM_PUBLIC_HOST_ROUTING", "false").lower() == "true"
    public_default_agency_slug: str = os.getenv('HM_PUBLIC_DEFAULT_AGENCY_SLUG', '')
    cloudinary_cloud_name: str = os.getenv("CLOUDINARY_CLOUD_NAME", "")
    cloudinary_api_key: str = os.getenv("CLOUDINARY_API_KEY", "")
    cloudinary_api_secret: str = os.getenv("CLOUDINARY_API_SECRET", "")
    cloudinary_upload_preset: str = os.getenv("CLOUDINARY_UPLOAD_PRESET", "homematch_images")
    cloudinary_prefix: str = os.getenv("CLOUDINARY_PREFIX", "homematch")

    @property
    def allowed_origins(self) -> set[str]:
        raw = [o.strip() for o in self.origin.split(",") if o.strip()]
        origins = set(raw)
        for o in raw:
            if "://localhost" in o:
                origins.add(o.replace("://localhost", "://127.0.0.1"))
            elif "://127.0.0.1" in o:
                origins.add(o.replace("://127.0.0.1", "://localhost"))
        return origins


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.payment_mode not in {'manual_bank', 'payos'}:
        raise ValueError('HM_PAYMENT_MODE must be manual_bank or payos')
    if not 1<=s.smtp_port<=65535:
        raise ValueError('HM_SMTP_PORT must be a valid port')
    for network in s.trusted_proxies.split(","):
        if network.strip():
            ipaddress.ip_network(network.strip())
    if s.daily_calls < 0:
        raise ValueError("HM_DAILY_AI_CALLS must be nonnegative")
    if s.ai_daily_ceiling < s.daily_calls:
        raise ValueError('HM_AI_DAILY_CEILING must be at least HM_DAILY_AI_CALLS')
    if s.secure and not s.origin.startswith("https://"):
        raise ValueError("Secure mode requires HTTPS origin")
    return s


settings = get_settings()
