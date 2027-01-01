from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_ignore_empty=True,
        extra="ignore",
        populate_by_name=True,
    )

    database_url: str = "postgresql+psycopg://clinical:clinical@localhost:55440/clinical"
    content_dir: Path = REPO_ROOT / "content"
    # Необязательный сервер Apache Tika для DOCX/PDF, например http://localhost:9998
    tika_url: str | None = None
    default_data_class: str = "synthetic"
    # Адреса доверенных шлюзов задаёт администратор, клиент их не передаёт.
    model_provider: Literal["openrouter", "local", "disabled"] = "disabled"
    synthetic_reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    litellm_url: str | None = None
    litellm_model: str | None = Field(None, validation_alias=AliasChoices("SYNTHETIC_MODEL", "LITELLM_MODEL"))
    litellm_key: SecretStr | None = None
    local_litellm_url: str | None = None
    local_litellm_model: str | None = None
    local_litellm_key: SecretStr | None = None
    model_timeout: float = Field(30, gt=0, le=180)
    model_max_calls: int = Field(20, ge=1, le=500)
    model_review: bool = False
    course_gap_days: int = Field(0, ge=0, le=365)
    auth_cookie_secure: bool = False
    extraction_worker: bool = True
    # Базовый IRI для постоянных идентификаторов при выгрузке в RDF
    base_iri: str = "https://clinical-system.local/"


settings = Settings()
