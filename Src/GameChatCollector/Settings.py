"""Runtime settings read from environment variables and .env."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Paths and credentials; secrets come only from the environment or .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    youtube_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices("YOUTUBE_API_KEY", "YT_API"))
    data_dir: Path = Field(default=Path("Data"), validation_alias=AliasChoices("DATA_DIR"))
    config_dir: Path = Field(default=Path("Config"), validation_alias=AliasChoices("CONFIG_DIR"))
    dataset_dir: Path = Field(default=Path("Dataset"), validation_alias=AliasChoices("DATASET_DIR"))
    author_hash_secret: SecretStr | None = Field(default=None, validation_alias=AliasChoices("AUTHOR_HASH_SECRET"))

    @property
    def catalog_path(self) -> Path:
        """Path of the SQLite catalog."""
        return self.data_dir / "Catalog.sqlite"

    @property
    def raw_dir(self) -> Path:
        """Root of the raw store."""
        return self.data_dir / "Raw"

    @property
    def normalized_messages_dir(self) -> Path:
        """Root of the normalized message Parquet files."""
        return self.data_dir / "Normalized" / "Messages"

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
