"""All configuration, read once from the environment (and the repo-root ``.env``).

Variable names follow the video-agent project (``MINIO_*``, ``OPENROUTER_*``,
``VIDEO_*``, ``SSO_*``) so the same values can be copied across.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/src/app/config.py -> repo root
_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_ENV), ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # --- database ---------------------------------------------------------------
    database_host: str = "127.0.0.1"
    database_port: int = 5438
    database_user: str = "postgres"
    database_pass: SecretStr = SecretStr("postgres")
    database_db: str = "video_intro"

    # --- api --------------------------------------------------------------------
    api_host: str = "127.0.0.1"
    api_port: int = 8008
    max_photo_bytes: int = 10 * 1024 * 1024

    # --- object storage (MinIO / S3) ---------------------------------------------
    # Internal endpoint: what this backend talks to. Public endpoint: what presigned
    # URLs carry, so the browser *and the video provider* can fetch them. The
    # provider fetches the photo from the internet, so the public endpoint must be
    # reachable from outside for generation to work.
    minio_internal_endpoint_url: str | None = None
    minio_public_endpoint_url: str | None = None
    minio_endpoint_url: str | None = None  # fallback for both
    minio_access_key: str | None = None
    minio_secret: SecretStr | None = Field(default=None)
    minio_secret_key: SecretStr | None = Field(default=None)
    minio_bucket: str | None = None
    minio_region: str = "us-east-1"
    minio_create_bucket: bool = False
    minio_root_prefix: str = "video-intro"
    minio_presigned_get_expiry_seconds: int = 86400

    # Object key of the static intro clip shown on step 2.
    intro_video_key: str | None = None

    # --- OpenRouter video generation ---------------------------------------------
    openrouter_api_key: SecretStr | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1/"
    video_model_name: str = "alibaba/wan-3.0-prime"
    video_duration_seconds: int = 5
    video_resolution: str = "480p"
    video_aspect_ratio: str = "16:9"
    video_generate_audio: bool = True
    video_prompt: str = (
        "Start exactly on the supplied photo as the first frame and preserve the person's "
        "exact identity, face, skin tone and hairstyle throughout. In one smooth continuous "
        "camera move, the scene transitions into a bright, modern, high-end dental clinic: "
        "the same person is now a friendly, confident dentist in a clean white coat, "
        "standing beside a modern dental chair under a soft examination light. They are at "
        "work with a relaxed, smiling patient seated upright, calmly showing a tablet with "
        "a bright smile design, then giving a reassuring gesture. The dentist then turns "
        "to the camera with a proud, warm smile and a confident nod. Cinematic commercial "
        "style, smooth dolly-in, shallow depth of field, soft white and teal lighting. "
        "Uplifting inspiring music with soft clinic ambience, no dialogue. No medical "
        "instruments inside the mouth, no open-mouth close-ups, no blood, no masks; no "
        "on-screen text, logos or watermarks."
        # Alibaba's output moderation ("Green net") rejected renders that showed an
        # invasive procedure (handpiece in an open mouth, masks, "operating").
    )
    video_poll_interval_seconds: int = 20
    video_max_wait_seconds: int = 1800
    video_connect_timeout_seconds: float = 30
    video_read_timeout_seconds: float = 90
    video_max_attempts: int = 5

    worker_idle_sleep_seconds: float = 3

    # --- Wise SSO ----------------------------------------------------------------
    # Off: no sign-in. Each browser gets an anonymous user on its first visit
    # (``/auth/login`` creates it and sets the session cookie). On: Wise SSO.
    sso_enabled: bool = False
    anonymous_session_max_age_seconds: int = 365 * 24 * 3600
    sso_url: str = ""
    sso_app_slug: str = ""
    sso_client_id: str = ""
    sso_client_secret: SecretStr = SecretStr("")
    sso_redirect_uri: str = ""
    sso_post_logout_redirect_uri: str = ""
    sso_issuer: str = ""
    session_cookie_name: str = "vi_session"
    session_max_age_seconds: int = 7 * 24 * 3600

    @model_validator(mode="after")
    def _normalise(self) -> "Settings":
        self.sso_url = self.sso_url.rstrip("/")
        if not self.openrouter_base_url.endswith("/"):
            self.openrouter_base_url += "/"
        return self

    # --- derived -------------------------------------------------------------------
    @property
    def database_url(self) -> str:
        pw = self.database_pass.get_secret_value()
        return (
            f"postgresql+psycopg://{self.database_user}:{pw}@"
            f"{self.database_host}:{self.database_port}/{self.database_db}"
        )

    @property
    def s3_internal_endpoint(self) -> str | None:
        return self.minio_internal_endpoint_url or self.minio_endpoint_url

    @property
    def s3_public_endpoint(self) -> str | None:
        return self.minio_public_endpoint_url or self.minio_endpoint_url

    @property
    def s3_secret(self) -> str | None:
        secret = self.minio_secret_key or self.minio_secret
        return secret.get_secret_value() if secret else None

    @property
    def issuer(self) -> str:
        return self.sso_issuer or f"{self.sso_url}/application/o/{self.sso_app_slug}/"

    @property
    def jwks_url(self) -> str:
        return f"{self.sso_url}/application/o/{self.sso_app_slug}/jwks"

    @property
    def cookie_secure(self) -> bool:
        return self.sso_redirect_uri.startswith("https://")

    def missing_sso(self) -> list[str]:
        required = {
            "SSO_URL": self.sso_url,
            "SSO_APP_SLUG": self.sso_app_slug,
            "SSO_CLIENT_ID": self.sso_client_id,
            "SSO_CLIENT_SECRET": self.sso_client_secret.get_secret_value(),
            "SSO_REDIRECT_URI": self.sso_redirect_uri,
        }
        return [name for name, value in required.items() if not value]


@lru_cache
def get_settings() -> Settings:
    return Settings()
