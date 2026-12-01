"""Dated paid-price table and cost arithmetic. Exact Decimal values, no floats."""

from datetime import date
from decimal import Decimal

from harness.pricing import PRICES, PRICES_RETRIEVED, cost_usd, price_for, total_cost_usd

JUDGE, CHEAP = "gemini-3.8-flash", "gemini-3.5-flash-lite"


def test_both_models_in_use_are_priced_today():
    for model in (JUDGE, CHEAP):
        assert price_for(model, PRICES_RETRIEVED) is not None


def test_judge_price_doubles_on_jan_1_2027():
    dec31, jan1 = price_for(JUDGE, date(2026, 12, 31)), price_for(JUDGE, date(2027, 1, 1))
    assert (dec31.input_per_m, dec31.output_per_m) == (Decimal("0.75"), Decimal("3.75"))
    assert (jan1.input_per_m, jan1.output_per_m) == (Decimal("1.50"), Decimal("7.50"))


def test_bands_never_overlap():
    for model, bands in PRICES.items():
        for day in (date(2026, 11, 30), date(2026, 12, 31), date(2027, 1, 1), date(2028, 6, 1)):
            assert sum(b.applies_on(day) for b in bands) <= 1, (model, day)


def test_cost_of_one_call():
    # 1,000 in at $0.30/M + (200 out + 100 thinking) at $2.50/M = 0.0003 + 0.00075
    assert cost_usd(CHEAP, 1000, 200, 100, PRICES_RETRIEVED) == Decimal("0.00105")


def test_thinking_tokens_cost_the_output_price():
    no_thinking = cost_usd(JUDGE, 0, 1_000_000, 0, date(2026, 12, 1))
    all_thinking = cost_usd(JUDGE, 0, 0, 1_000_000, date(2026, 12, 1))
    assert no_thinking == all_thinking == Decimal("3.75")


def test_unknown_tokens_or_model_give_unknown_cost():
    assert cost_usd(CHEAP, 10, 10, None, PRICES_RETRIEVED) is None
    assert cost_usd(None, 10, 10, 0, PRICES_RETRIEVED) is None          # fake runs
    assert cost_usd("gemini-9-ultra", 10, 10, 0, PRICES_RETRIEVED) is None


def test_totals_are_all_or_nothing():
    assert total_cost_usd([Decimal("0.1"), Decimal("0.2")]) == Decimal("0.3")
    assert total_cost_usd([Decimal("0.1"), None]) is None     # never a partial total
    assert total_cost_usd([]) is None
