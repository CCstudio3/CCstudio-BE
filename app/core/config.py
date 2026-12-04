"""환경변수 → Settings. Spring의 application.yml 자리."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openai_api_key: str = ""
    # 개발 기본값. 실제로 사용할 이미지·텍스트 모델은 환경변수로 설정한다.
    openai_image_model: str = "gpt-image-2.6-sunburst"  # 시안·레이어 분리
    openai_text_model: str = "gpt-6-luna"  # 한→영 번역. 제일 싼 것으로
    openai_vision_model: str = "gpt-6-luna"  # 시안의 구성품·바닥 경계 배정
    openai_draft_quality: str = "medium"  # 시안은 손님이 고르는 용도
    openai_layer_quality: str = "high"  # 레이어는 오려야 하므로 실루엣이 깨끗해야
    admin_password: str = "1234"
    secret_key: str = "dev-insecure-change-me"  # 서명 URL용. 개업 전 교체

    draft_quota: int = 3
    blueprint_quota: int = 3

    output_dir: Path = Path.home() / "Desktop" / "CCstudio"
    storage_dir: Path = Path("./storage")
    static_dir: Path = Path("./static")
    database_url: str = "postgresql+psycopg://ccstudio:change-me@127.0.0.1:5432/ccstudio"

    asset_ttl_hours: int = 24
    result_ttl_days: int = 7
    session_ttl_hours: int = 4
    signed_url_ttl_minutes: int = 30

    max_workers: int = 2


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
