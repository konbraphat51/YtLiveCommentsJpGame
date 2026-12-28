"""Typed model of Config/CommentCollection.yaml: when and how far post-stream comments are collected."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class CommentCollectionSettings(BaseModel):
    """Limits of the comment stage; a missing file leaves it off in the daemon."""

    model_config = ConfigDict(frozen=True)

    is_enabled: bool = False
    min_age_days: int = Field(default=14, ge=0)
    max_calls_per_video: int = Field(default=300, ge=1)
    reserve_units: int = Field(default=500, ge=0)
    max_failures: int = Field(default=3, ge=1)

    @classmethod
    def load(cls, path: Path) -> CommentCollectionSettings:
        """Loads and validates the settings file."""
        if not path.exists():
            return cls()
        with path.open(encoding="utf-8") as file:
            return cls.model_validate(yaml.safe_load(file) or {})
