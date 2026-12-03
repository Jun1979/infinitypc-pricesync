"""Markup math. Pure functions, no I/O, easy to test."""
from __future__ import annotations

ROUNDINGS = (0, 1, 5, 10)  # 0 = only round to 2 decimals


def round_price(value: float, step: int) -> float:
    if step and step > 0:
        # round UP to the next step so a markup is never silently reduced
        import math
        return float(math.ceil(value / step) * step)
    return round(value, 2)


def apply_markup(cost: float, mode: str, amount: float, step: int = 0) -> float:
    """mode: 'percent' (markup on cost) or 'fixed' (peso add-on)."""
    if cost is None or cost < 0:
        raise ValueError("cost must be a non-negative number")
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
    if srp and price > srp:
        flags.append("above_srp")
    if cost and price < cost:
        flags.append("below_cost")
    if price <= 0:
        flags.append("zero_price")
    return flags
