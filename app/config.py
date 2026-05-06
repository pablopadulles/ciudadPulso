"""
app/config.py
─────────────
Configuración centralizada via pydantic-settings.
Las variables se leen de .env o variables de entorno.
"""
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database
    database_url: str = "postgresql+asyncpg://cp_user:cp_secret@localhost:5432/ciudadpulso"
    database_url_sync: str = "postgresql+psycopg2://cp_user:cp_secret@localhost:5432/ciudadpulso"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Celery
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    redbeat_redis_url: str = "redis://localhost:6379/3"

    # Anthropic
    anthropic_api_key: str = ""

    # Auth
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440  # 24 hours

    # CORS
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:8080"]

    # Scan defaults
    scan_delay_between_sources_s: int = 4    # delay entre fuentes para evitar rate limit
    scan_timeout_s: int = 90                  # timeout por fuente
    scan_max_results_per_source: int = 5      # max resultados por fuente
    cache_ttl_stats_s: int = 300              # cache de stats (5 min)
    cache_ttl_results_s: int = 120            # cache de resultados (2 min)

    class Config:
        env_file = ".env"
        case_sensitive = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
