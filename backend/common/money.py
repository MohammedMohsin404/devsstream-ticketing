"""Exact integer poisha arithmetic helpers (1 BDT = 100 poisha).

Zero floating-point operations are permitted anywhere in monetary calculations.
"""

from __future__ import annotations

POISHA_PER_BDT = 100


def round_half_up_div(numerator: int, denominator: int) -> int:
    """Compute exact round-half-up division numerator / denominator for integers.

    For non-negative numerator and positive denominator:
    exact remainder * 2 >= denominator rounds up by 1.
    """
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    if numerator < 0:
        return -round_half_up_div(-numerator, denominator)
    quotient, remainder = divmod(numerator, denominator)
    if remainder * 2 >= denominator:
        return quotient + 1
    return quotient


def pct_of_poisha(amount_poisha: int, rate_bps: int) -> int:
    """Compute percentage of integer poisha using basis points (1% = 100 bps).

    Examples:
        12%  -> rate_bps = 1200
        8%   -> rate_bps = 800
        15%  -> rate_bps = 1500
        2.5% -> rate_bps = 250
        5%   -> rate_bps = 500
        90%  -> rate_bps = 9000
        50%  -> rate_bps = 5000
    Rounded half-up to the nearest integer poisha.
    """
    if not isinstance(amount_poisha, int) or not isinstance(rate_bps, int):
        raise TypeError("amount_poisha and rate_bps must be integers")
    return round_half_up_div(amount_poisha * rate_bps, 10_000)


def round_poisha_to_whole_bdt_poisha(amount_poisha: int) -> int:
    """Round an integer poisha amount half-up to the nearest whole BDT (multiple of 100 poisha)."""
    if not isinstance(amount_poisha, int):
        raise TypeError("amount_poisha must be an integer")
    whole_bdt = round_half_up_div(amount_poisha, POISHA_PER_BDT)
    return whole_bdt * POISHA_PER_BDT


def poisha_to_bdt_int(amount_poisha: int) -> int:
    """Convert an exact multiple-of-100 poisha value to integer BDT."""
    if amount_poisha % POISHA_PER_BDT != 0:
        raise ValueError(f"Expected whole BDT poisha multiple of 100, got {amount_poisha}")
    return amount_poisha // POISHA_PER_BDT


def format_bdt_from_poisha(amount_poisha: int, *, include_decimals: bool = True) -> str:
    """Format integer poisha as a human-readable BDT string without floats."""
    sign = "-" if amount_poisha < 0 else ""
    abs_val = abs(amount_poisha)
    bdt, poisha = divmod(abs_val, POISHA_PER_BDT)
    if include_decimals:
        return f"{sign}{bdt:,}.{poisha:02d}"
    return f"{sign}{bdt:,}"
