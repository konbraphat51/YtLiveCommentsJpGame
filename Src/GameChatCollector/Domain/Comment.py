"""State of the post-stream comments of a video, tracked apart from the chat state machine of the video."""

from __future__ import annotations

from enum import StrEnum


class CommentState(StrEnum):
    """Where the comments of a video are in the comment branch of the pipeline."""

    FETCHED = "FETCHED"
    NORMALIZED = "NORMALIZED"
    # the uploader turned comments off
    DISABLED = "DISABLED"
    # the video is private or deleted
    UNAVAILABLE = "UNAVAILABLE"
    # retried until the failure limit
    FAILED = "FAILED"
