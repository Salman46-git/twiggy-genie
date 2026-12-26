from functools import lru_cache

from pydantic import AnyHttpUrl
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./data/twiggy.db"
    app_base_url: str = "http://localhost:8000"
    app_env: str = "development"
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str = "gpt-4.1-mini"
    travel_speed_kmh: float = 20.0
    simulator_stage_seconds: int = 30
    token_ttl_hours: int = 720
    confirmation_ttl_seconds: int = 600
    max_order_total_inr: int = 2000
    cookie_secure: bool = False
    twiggy_eval_locations_json: str | None = None
    eval_input_usd_per_1m_tokens: str | None = None
    eval_output_usd_per_1m_tokens: str | None = None

    @property
    def mcp_resource_url(self) -> AnyHttpUrl:
        base = self.app_base_url.rstrip("/")
        return AnyHttpUrl(f"{base}/mcp")


@lru_cache
def get_settings() -> Settings:
    return Settings()

