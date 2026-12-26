import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.mark.parametrize("url", ["postgres://user:pass@host/db", "postgresql://user:pass@host/db"])
def test_render_postgres_urls_use_psycopg(url):
    settings = Settings(database_url=url)
    assert settings.database_url == "postgresql+psycopg://user:pass@host/db"


def test_production_rejects_sqlite_database():
    with pytest.raises(ValidationError, match="PostgreSQL in production"):
        Settings(_env_file=None, app_env="production", database_url="sqlite:///./data/twiggy.db")
