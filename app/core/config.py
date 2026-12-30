import os

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SESSION_SECRET_KEY = "super-secret-session-key-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", hide_input_in_errors=True)

    # Core
    ENVIRONMENT: str = Field(
        default="production", description="Environment: development or production"
    )
    GEMINI_API_KEY: str | None = Field(
        default=None,
        repr=False,
        description="Google Gemini API key; first nonempty value only, with environment precedence",
    )
    OPENAI_API_KEY: str | None = Field(default=None, repr=False, description="OpenAI API Key")
    ANTHROPIC_API_KEY: str | None = Field(default=None, repr=False, description="Anthropic API Key")
    OPENROUTER_API_KEY: str | None = Field(
        default=None, repr=False, description="OpenRouter API Key"
    )
    LOG_LEVEL: str = "INFO"
    SESSION_SECRET_KEY: str = Field(
        default=DEFAULT_SESSION_SECRET_KEY, repr=False, description="Secret key for session signing"
    )

    # Paths
    DATA_DIR: str = "/data"
    MEDIA_DIR: str | None = Field(
        default=None, description="Optional processed-audio volume; enable in System > Storage"
    )

    # Web
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    BASE_URL: str = "http://localhost:8000"
    COOKIE_SECURE: bool = False
    TRUST_PROXY_HEADERS: bool = False

    # Processing
    PROCESSOR_IN_PROCESS: bool = True
    CLOUD_AUDIO: bool = True
    PROCESSOR_ENABLED: bool = True
    CHECK_INTERVAL_MINUTES: int = 60
    WHISPER_MODEL: str = "base"
    CUDA_SETUP: bool = False
    LOG_MAX_BYTES: int = 10 * 1024 * 1024  # 10 MB
    LOG_BACKUP_COUNT: int = 5
    MAX_FEED_BYTES: int = 10 * 1024 * 1024  # 10 MB
    MAX_DOWNLOAD_BYTES: int = 1500 * 1024 * 1024  # 1.5 GB
    MIN_FREE_SPACE_BYTES: int = 1024 * 1024 * 1024  # 1 GB
    FFMPEG_TIMEOUT_SECONDS: int = 7200  # 2 hours per FFmpeg operation
    ALLOW_PRIVATE_FEEDS: bool = True
    MAX_PROVIDER_CALLS_PER_JOB: int = Field(default=12, ge=1, le=100)
    PROVIDER_TIMEOUT_SECONDS: int = Field(default=300, ge=5, le=600)

    ANALYSIS_TIMEOUT_SECONDS: int | None = Field(default=None, ge=5, le=3600)

    @property
    def analysis_timeout_seconds(self) -> int:
        if self.ANALYSIS_TIMEOUT_SECONDS is not None:
            return self.ANALYSIS_TIMEOUT_SECONDS
        if "PROVIDER_TIMEOUT_SECONDS" in self.model_fields_set:
            return self.PROVIDER_TIMEOUT_SECONDS
        return 1800

    # Keep the uppercase property names used by existing clients and tests.
    @property
    def db_path(self) -> str:
        return os.path.join(self.DATA_DIR, "db", "podcasts.db")

    DB_PATH = db_path

    @property
    def podcasts_dir(self) -> str:
        """Base directory for all podcast data organized by podcast/episode"""
        return os.path.join(self.DATA_DIR, "podcasts")

    PODCASTS_DIR = podcasts_dir

    @property
    def feeds_dir(self) -> str:
        return os.path.join(self.DATA_DIR, "feeds")

    FEEDS_DIR = feeds_dir

    @property
    def artwork_dir(self) -> str:
        return os.path.join(self.DATA_DIR, "artwork")

    ARTWORK_DIR = artwork_dir

    @property
    def models_dir(self) -> str:
        return os.path.join(self.DATA_DIR, "models")

    MODELS_DIR = models_dir

    def get_episode_dir(self, podcast_slug: str, episode_slug: str) -> str:
        """Require two literal components; never allow aliases or root traversal."""
        from pathlib import Path

        for part in (podcast_slug, episode_slug):
            if (
                not part
                or part in {".", ".."}
                or any(c in part for c in "/\\\x00:")
                or part.endswith((" ", "."))
            ):
                raise ValueError("Invalid episode storage component")
        root = Path(self.PODCASTS_DIR).resolve()
        target = root / podcast_slug / episode_slug
        if target.resolve() != target or not target.is_relative_to(root):
            raise ValueError("Episode storage must not traverse filesystem aliases")
        return str(target)


settings = Settings()


def is_default_session_secret() -> bool:
    return settings.SESSION_SECRET_KEY.strip() in {
        "",
        DEFAULT_SESSION_SECRET_KEY,
        "replace-with-a-long-random-secret",
        "change-me",
        "changeme",
    }


# Ensure directories exist
for path in [
    os.path.dirname(settings.DB_PATH),
    settings.PODCASTS_DIR,
    settings.FEEDS_DIR,
    settings.ARTWORK_DIR,
    settings.MODELS_DIR,
]:
    os.makedirs(path, exist_ok=True)
