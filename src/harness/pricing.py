"""Dated table of Gemini's PAID prices, used to put a dollar figure on runs.

We run on the free tier, so nothing is actually billed. Cost here answers
"what would this cost on the paid tier?" from the token counts each response
reports. We never estimate tokens: if any count is missing, cost is None and
reports show "unknown". A model not in the table also gives None.

Prices change (gemini-3.8-flash doubles on Jan 1, 2027), so each price has the
dates it applies to, and every cost is computed for the date the call ran.
Update this table by re-reading the source page; never from memory.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

PRICES_SOURCE = "https://aistudio.google.com/docs/pricing"  # Standard tab, "Paid Tier" column
PRICES_RETRIEVED = date(2026, 11, 30)
PER_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class PriceBand:
    """USD per 1M tokens, valid from `valid_from` to `valid_to` (inclusive; None = open)."""
    input_per_m: Decimal
    output_per_m: Decimal          # Google: "Output price (including thinking tokens)"
    valid_from: date | None = None
    valid_to: date | None = None

    def applies_on(self, day: date) -> bool:
        return ((self.valid_from is None or day >= self.valid_from)
                and (self.valid_to is None or day <= self.valid_to))


# Text prices, paid tier, as read from PRICES_SOURCE on PRICES_RETRIEVED.
PRICES: dict[str, tuple[PriceBand, ...]] = {
    # Judge: scorer, reveal gate, leak check.
    "gemini-3.8-flash": (
        PriceBand(Decimal("0.75"), Decimal("3.75"), valid_to=date(2026, 12, 31)),
        PriceBand(Decimal("1.50"), Decimal("7.50"), valid_from=date(2027, 1, 1)),
    ),
    # Fallback judge if gemini-3.8-flash stays overloaded (Ana, Nov 30). Same source and date.
    "gemini-3.6-flash": (
        PriceBand(Decimal("0.75"), Decimal("3.75"), valid_to=date(2026, 12, 31)),
        PriceBand(Decimal("1.50"), Decimal("7.50"), valid_from=date(2027, 1, 1)),
    ),
    # Agents and buyers.
    "gemini-3.5-flash-lite": (
        PriceBand(Decimal("0.30"), Decimal("2.50")),
    ),
    # Second-family judge, on Groq. Source: https://console.groq.com/docs/models,
    # "price per 1M tokens", read Dec 1, 2026 (a different page and date from the rest).
    "openai/gpt-oss-120b": (
        PriceBand(Decimal("0.33"), Decimal("0.71"), valid_from=date(2026, 12, 1)),
    ),
}


def price_for(model: str | None, on: date) -> PriceBand | None:
    for band in PRICES.get(model or "", ()):
        if band.applies_on(on):
            return band
    return None


def cost_usd(model: str | None, input_tokens: int | None, output_tokens: int | None,
             thought_tokens: int | None, on: date) -> Decimal | None:
    """Paid-tier cost of one call, or None if the model or any token count is unknown.

    Thinking tokens are billed at the output price, on top of output tokens
    (the API reports them separately: total = input + output + thought).
    """
    band = price_for(model, on)
    if band is None or None in (input_tokens, output_tokens, thought_tokens):
        return None
    return (input_tokens * band.input_per_m
            + (output_tokens + thought_tokens) * band.output_per_m) / PER_MILLION


def total_cost_usd(costs: list[Decimal | None]) -> Decimal | None:
    """Sum of costs; None if the list is empty or any item is unknown (never a partial total)."""
    if not costs or any(c is None for c in costs):
        return None
    return sum(costs, Decimal(0))
