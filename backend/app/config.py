"""Job Hunter AI Backend Configuration."""

from pydantic_settings import BaseSettings


from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
    app_name: str = "Job Hunter AI"
    app_version: str = "0.1.0"
    debug: bool = False

    # Server
    host: str = "127.0.0.1"
    port: int = 8001

    # Database
    database_url: str = "sqlite:///./job_hunter.db"

    # CORS
    cors_origins: str = "http://localhost:5174,http://127.0.0.1:5174"

    # Orchestrator integration (optional)
    orchestrator_api_url: str | None = None
    orchestrator_api_key: str | None = None

settings = Settings()
