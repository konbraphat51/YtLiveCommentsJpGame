"""Runtime settings read from environment variables and .env."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from GameChatCollector.Domain.Vision import RunPolicy


class Settings(BaseSettings):
    """Paths and credentials; secrets come only from the environment or .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    youtube_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices("YOUTUBE_API_KEY", "YT_API"))
    data_dir: Path = Field(default=Path("Data"), validation_alias=AliasChoices("DATA_DIR"))
    config_dir: Path = Field(default=Path("Config"), validation_alias=AliasChoices("CONFIG_DIR"))
    # the catalog does many small random reads, so it belongs on an SSD even when DATA_DIR is on a large HDD (default: DATA_DIR/Catalog.sqlite)
    catalog_file: Path | None = Field(default=None, validation_alias=AliasChoices("CATALOG_PATH"))
    dataset_dir: Path = Field(default=Path("Dataset"), validation_alias=AliasChoices("DATASET_DIR"))
    author_hash_secret: SecretStr | None = Field(default=None, validation_alias=AliasChoices("AUTHOR_HASH_SECRET"))

    openai_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices("OPENAI_API_KEY"))
    openai_vision_model: str = Field(default="gpt-5.4-mini", validation_alias=AliasChoices("OPENAI_VISION_MODEL"))
    vision_bin_ms: int = Field(default=30 * 60_000, gt=0, validation_alias=AliasChoices("VISION_BIN_MS"))
    vision_frames_per_bin: int = Field(default=3, gt=0, validation_alias=AliasChoices("VISION_FRAMES_PER_BIN"))
    vision_run_policy: RunPolicy = Field(default=RunPolicy.ALWAYS, validation_alias=AliasChoices("VISION_RUN_POLICY"))
    vision_daily_budget_usd: float = Field(default=1.0, ge=0, validation_alias=AliasChoices("VISION_DAILY_BUDGET_USD"))
    vision_total_budget_usd: float = Field(default=9.0, ge=0, validation_alias=AliasChoices("VISION_TOTAL_BUDGET_USD"))
    # "en", "ja" or "auto" (follow the system locale)
    ui_language: str = Field(default="auto", validation_alias=AliasChoices("UI_LANGUAGE"))

    @property
    def catalog_path(self) -> Path:
        """Path of the SQLite catalog (CATALOG_PATH, else DATA_DIR/Catalog.sqlite)."""
        return self.catalog_file or self.data_dir / "Catalog.sqlite"

    @property
    def raw_dir(self) -> Path:
        """Root of the raw store."""
        return self.data_dir / "Raw"

    @property
    def normalized_messages_dir(self) -> Path:
        """Root of the normalized message Parquet files."""
        return self.data_dir / "Normalized" / "Messages"

    @property
    def normalized_comments_dir(self) -> Path:
        """Root of the normalized comment Parquet files."""
        return self.data_dir / "Normalized" / "Comments"

    @property
    def frames_dir(self) -> Path:
        """Root of the stored frame JPEGs (Frames/{video_id}/{offset_s}.jpg)."""
        return self.data_dir / "Frames"

    def require_openai_key(self) -> str:
        """Returns the OpenAI API key or raises if it is not configured."""
        if self.openai_api_key is None:
            raise RuntimeError("Set OPENAI_API_KEY in the environment or .env to use the vision stages")
        return self.openai_api_key.get_secret_value()

    def require_author_secret(self) -> str:
        """Returns the author-hash secret or raises if it is not configured."""
        if self.author_hash_secret is None:
            raise RuntimeError("Set AUTHOR_HASH_SECRET (a long random string) in .env before normalizing chat")
        return self.author_hash_secret.get_secret_value()

    def require_api_key(self) -> str:
        """Returns the API key or raises if it is not configured."""
        if self.youtube_api_key is None:
            raise RuntimeError("Set YOUTUBE_API_KEY (or YT_API) in the environment or .env")
        return self.youtube_api_key.get_secret_value()
