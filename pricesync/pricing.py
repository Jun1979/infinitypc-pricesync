"""Markup math. Pure functions, no I/O, easy to test."""
from __future__ import annotations

import math

ROUNDINGS = (0, 1, 5, 10)  # 0 = only round to 2 decimals


def round_price(value: float, step: int) -> float:
    if step and step > 0:
        # round UP to the next step so a markup is never silently reduced
        # round(.., 6) first: 1400.0000000000002 must not jump to the next step
        return float(math.ceil(round(value / step, 6)) * step)
    return round(value, 2)


def apply_markup(cost: float, mode: str, amount: float, step: int = 0) -> float:
    """mode: 'percent' (markup on cost) or 'fixed' (peso add-on)."""
    if cost is None or not math.isfinite(cost) or cost < 0:
        raise ValueError("cost must be a non-negative number")
    if not math.isfinite(amount):
        raise ValueError("markup amount must be a number")
    if mode == "percent" and amount < -100:
        raise ValueError("a markup below -100% would make the price negative")
    if mode == "percent":
        raw = cost * (1 + amount / 100.0)
    elif mode == "fixed":
        raw = cost + amount
    else:
        raise ValueError(f"unknown markup mode: {mode}")
    return round_price(raw, step)


def flag_item(price: float, cost: float, srp: float | None) -> list[str]:
    """Warning flags shown in the staging table."""
    flags: list[str] = []
    if srp and price is not None and math.isfinite(price) and price > srp:
        flags.append("above_srp")
    if cost and price is not None and math.isfinite(price) and price < cost:
        flags.append("below_cost")
    if price is None or not math.isfinite(price) or price <= 0:
        flags.append("zero_price")
    return flags


def apply_margin_vat(cost: float, margin_pct: float, step: int, vat_rate: float,
                     cost_incl: bool, price_incl: bool) -> float:
    """PriceFlow's engine: strip VAT from the cost if it includes it, apply the
    margin on the net cost, add VAT back if prices are VAT-inclusive. Same math
    as priceflow.Pricing (net_cost / gross_price), kept pure here for testing."""
    if cost is None or not math.isfinite(cost) or cost < 0 or not math.isfinite(margin_pct) or margin_pct < -100:
        raise ValueError("invalid cost or margin")
    f = 1.0 + vat_rate / 100.0
    net_cost = cost / f if cost_incl else cost
    net_price = net_cost * (1 + margin_pct / 100.0)
    gross = net_price * f if price_incl else net_price
    return round_price(gross, step)
