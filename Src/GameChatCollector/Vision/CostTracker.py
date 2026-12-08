"""Estimates vision spending from token usage and enforces the daily and lifetime budgets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Protocol

import yaml


@dataclass(frozen=True)
class PriceTable:
    """USD per 1M tokens per model, the Batch API price share and per-frame token estimates."""

    prices: dict[str, tuple[float, float]]
    batch_price_share: float
    estimated_input_tokens: int
    estimated_output_tokens: int

    @classmethod
    def load(cls, path: Path) -> PriceTable:
        """Loads Config/VisionPrices.yaml."""
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        prices = {model: (float(p["input"]), float(p["output"])) for model, p in raw["prices_usd_per_million_tokens"].items()}
        return cls(prices, float(raw["batch_price_share"]), int(raw["estimated_input_tokens_per_frame"]), int(raw["estimated_output_tokens_per_frame"]))


class SpendLedger(Protocol):
    """Persistent record of estimated USD spent per day."""

    def add_spend(self, day: date, usd: float) -> None:
        """Adds usd (possibly negative) to a day."""

    def get_spend(self, day: date) -> float:
        """Returns the USD spent on a day."""

    def get_total_spend(self) -> float:
        """Returns the USD spent over all days."""


class CostTracker:
    """Prices judgments, estimates submissions and answers whether a spend fits both budgets."""

    def __init__(self, table: PriceTable, ledger: SpendLedger, model: str, daily_budget_usd: float, total_budget_usd: float) -> None:
        """Creates the tracker; raises ValueError if the model has no price."""
        if model not in table.prices:
            raise ValueError(f"No price for {model} in Config/VisionPrices.yaml")
        self._table = table
        self._ledger = ledger
        self._model = model
        self._daily_budget_usd = daily_budget_usd
        self._total_budget_usd = total_budget_usd

    def price(self, input_tokens: int, output_tokens: int, is_batch: bool) -> float:
        """Returns the USD cost of one response."""
        price_in, price_out = self._table.prices[self._model]
        cost = (input_tokens * price_in + output_tokens * price_out) / 1_000_000
        return cost * self._table.batch_price_share if is_batch else cost

    def estimate(self, frames: int, is_batch: bool) -> float:
        """Returns the expected USD cost of classifying frames."""
        return frames * self.price(self._table.estimated_input_tokens, self._table.estimated_output_tokens, is_batch)

    def remaining(self, now: datetime) -> float:
        """Returns the USD that may still be spent now: the smaller of the daily and the lifetime remainder."""
        daily = self._daily_budget_usd - self._ledger.get_spend(to_spend_day(now))
        total = self._total_budget_usd - self._ledger.get_total_spend()
        return max(min(daily, total), 0.0)

    def can_afford(self, usd: float, now: datetime) -> bool:
        """Returns True if usd fits both budgets."""
        return usd <= self.remaining(now) + 1e-12

    def record(self, usd: float, day: date) -> None:
        """Adds spend (or, when negative, releases a reservation) on a day."""
        self._ledger.add_spend(day, usd)


def to_spend_day(moment: datetime) -> date:
    """The day (UTC) a spend is booked on."""
    return moment.astimezone(UTC).date()
