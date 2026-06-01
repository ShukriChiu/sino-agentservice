from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ican_base_url: str = Field(
        default="https://ican.sinocare.com",
        description="iCan SCRM base URL",
    )
    ican_token: str = Field(
        default="",
        validation_alias=AliasChoices("ICAN_TOKEN", "SINO_SCRM_TOKEN"),
        description="sino-auth token (decoded TOKEN cookie value, JWT). ~24h TTL.",
    )
    # OAuth2 (same as icancgm-cli / sino auth login) — preferred for production
    sino_client_basic: str = Field(
        default="",
        description='Pre-encoded "Basic xxx" for /api/sino-auth/oauth/token',
    )
    sino_client_id: str = Field(default="", description="OAuth2 client_id")
    sino_client_secret: str = Field(default="", description="OAuth2 client_secret")
    ican_username: str = Field(
        default="",
        description="SCRM account (e.g. shujian.zhao — @sinocare.com appended if no @)",
    )
    ican_password: str = Field(default="", description="Plain password for password grant")
    ican_token_cache_path: str = Field(
        default="",
        description="JSON cache for access+refresh tokens (default: ~/.config/sino/agentservice_token.json)",
    )
    ican_refresh_margin_seconds: int = Field(
        default=3600,
        description="Refresh this many seconds before access_token expiry (default 1h)",
    )
    ican_token_refresh_loop_seconds: int = Field(
        default=120,
        description="Background task interval to proactive-refresh idle tokens",
    )
    ican_default_source: str = Field(
        default="Agent/sino-agentservice",
        description="Default sourceDescr for sensitive-data endpoints (audit log).",
    )
    request_timeout_s: float = Field(default=15.0)

    log_level: str = Field(default="INFO")

    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        description="Comma-separated browser origins allowed for CORS.",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
