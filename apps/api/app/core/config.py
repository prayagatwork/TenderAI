from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "TenderAI Enterprise"
    api_prefix: str = "/api"
    environment: str = "development"
    database_url: str = "sqlite:///./tenderai.db"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    seed_csv_path: str = "../../dryrun0/cppp_enriched_latest_tenders.csv"
    upload_dir: str = "./storage/uploads"
    max_upload_mb: int = 25

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def resolved_seed_csv_path(self) -> Path:
        api_root = Path(__file__).resolve().parents[2]
        return (api_root / self.seed_csv_path).resolve()

    @property
    def resolved_upload_dir(self) -> Path:
        path = Path(self.upload_dir)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path
        return path.resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
