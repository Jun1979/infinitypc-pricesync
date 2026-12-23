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


DEFAULT_JUMP_PCT = 30.0


def jump_percent(price, last_price) -> float | None:
    """How far the new price is from the price last pushed, in percent (None when there is nothing to compare)."""
    try:
        if last_price is None or price is None or not math.isfinite(price) or not math.isfinite(last_price) or last_price <= 0:
            return None
    except TypeError:
        return None
    return round((price - last_price) / last_price * 100.0, 1)


def break_even(cost: float, vat_rate: float = 0.0, cost_incl: bool = True, price_incl: bool = True) -> float:
    """Lowest selling price that does not lose money, on the same VAT basis as the selling price.
    A Dealer Price without VAT (added at invoice) sold at a VAT-inclusive price must recover cost + VAT."""
    f = 1.0 + vat_rate / 100.0
    net = cost / f if cost_incl else cost
    return round(net * f if price_incl else net, 2)


def flag_item(price: float, cost: float, srp: float | None, last_price: float | None = None,
              jump_pct: float = DEFAULT_JUMP_PCT, floor: float | None = None) -> list[str]:
    """Warning flags shown in the staging table. big_jump = the price moved more than jump_pct percent
    (up or down) from the price last pushed to the website: a supplier typo (1,250 read as 12,500) or a
    wrong markup would otherwise go live silently.
    floor = the VAT-aware break-even price (see break_even); without it the plain cost is used."""
    floor = cost if floor is None else floor
    flags: list[str] = []
    jp = jump_percent(price, last_price)
    if jp is not None and jump_pct > 0 and abs(jp) >= jump_pct:
        flags.append("big_jump")
    if srp and price is not None and math.isfinite(price) and price > srp:
        flags.append("above_srp")
    if cost and price is not None and math.isfinite(price) and price < floor:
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
