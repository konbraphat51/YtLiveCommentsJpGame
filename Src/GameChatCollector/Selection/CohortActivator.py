"""Turns the PASSED channels of one policy version and reference date into the collected cohort (table channels)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from GameChatCollector.Domain.Video import CohortChannel
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository


@dataclass(frozen=True)
class ChannelAttributes:
    """Curated attributes of one channel (Config/Channels.csv)."""

    group_name: str | None
    is_vtuber: bool | None
    tags: tuple[str, ...]


def load_channel_attributes(path: Path) -> dict[str, ChannelAttributes]:
    """Reads Config/Channels.csv (channel_id, group_name, is_vtuber, tags); a missing file means no attributes."""
    if not path.exists():
        return {}
    attributes: dict[str, ChannelAttributes] = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            flag = (row.get("is_vtuber") or "").strip().lower()
            attributes[row["channel_id"].strip()] = ChannelAttributes(
                group_name=(row.get("group_name") or "").strip() or None,
                is_vtuber=True if flag in ("1", "true", "yes") else False if flag in ("0", "false", "no") else None,
                tags=tuple(t.strip() for t in (row.get("tags") or "").split(";") if t.strip()),
            )
    return attributes


@dataclass(frozen=True)
class ActivationReport:
    """Result of one activation."""

    activated: int
    deactivated: int


class CohortActivator:
    """Copies PASSED channels into the collection tables; channels that left the cohort become inactive."""

    def __init__(self, catalog: CatalogRepository, collection: CollectionRepository, attributes: dict[str, ChannelAttributes]) -> None:
        """Creates the activator."""
        self._catalog = catalog
        self._collection = collection
        self._attributes = attributes

    def activate(self, policy_version: str, reference_date: str, now: datetime) -> ActivationReport:
        """Activates the cohort of one policy version and reference date."""
        passed = [r for r in self._catalog.iterate_eligibility(policy_version, reference_date) if r.status == "PASSED"]
        for record in passed:
            extra = self._attributes.get(record.channel_id, ChannelAttributes(None, None, ()))
            channel = CohortChannel(
                channel_id=record.channel_id,
                title=str(record.channel.get("title", "")),
                subscriber_count=record.channel.get("subscriber_count"),
                policy_version=policy_version,
                reference_date=reference_date,
                group_name=extra.group_name,
                is_vtuber=extra.is_vtuber,
                tags=extra.tags,
            )
            self._collection.upsert_channel(channel, now)
        deactivated = self._collection.deactivate_channels_except({r.channel_id for r in passed})
        return ActivationReport(len(passed), deactivated)
