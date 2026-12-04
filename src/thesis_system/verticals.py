"""Host checks for same-expiry, one-to-one vertical debit proposals."""

from decimal import Decimal
from typing import Literal

from thesis_system.domain.market import OptionQuote


def vertical_structure(
    right: Literal["call", "put"],
) -> Literal["call_debit_spread", "put_debit_spread"]:
    return "call_debit_spread" if right == "call" else "put_debit_spread"


def vertical_debit(long: OptionQuote, short: OptionQuote, fee_per_leg: float) -> float | None:
    if (
        long.contract_symbol == short.contract_symbol
        or long.underlying_symbol != short.underlying_symbol
        or long.right != short.right
        or long.expiry != short.expiry
        or not long.multiplier
        or short.multiplier != long.multiplier
    ):
        return None
    width = Decimal(str(short.strike)) - Decimal(str(long.strike))
    if long.right == "put":
        width = -width
    debit = Decimal(str(long.ask)) - Decimal(str(short.bid))
    if debit <= 0 or debit + 2 * Decimal(str(fee_per_leg)) / long.multiplier >= width:
        return None
    return float(debit)
