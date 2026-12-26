from functools import lru_cache

from pydantic import AnyHttpUrl, field_validator, model_validator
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

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        # Render supplies postgres:// (or postgresql://); psycopg 3 is installed.
        if isinstance(value, str) and value.startswith("postgres://"):
            return "postgresql+psycopg://" + value.removeprefix("postgres://")
        if isinstance(value, str) and value.startswith("postgresql://"):
            return "postgresql+psycopg://" + value.removeprefix("postgresql://")
        return value

    @model_validator(mode="after")
    def require_production_database(self):
        if self.app_env.lower() == "production" and self.database_url.startswith("sqlite"):
            raise ValueError("DATABASE_URL must use PostgreSQL in production")
        return self

    @property
    def mcp_resource_url(self) -> AnyHttpUrl:
        base = self.app_base_url.rstrip("/")
        return AnyHttpUrl(f"{base}/mcp")


@lru_cache
def get_settings() -> Settings:
    return Settings()

