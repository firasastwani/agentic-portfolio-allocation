"""Hard risk limits. Human-written and fixed; only the orchestrator calls these (plan section 9)."""

from decimal import Decimal
from math import isfinite

from thesis_system.config import ExecutionConfig, RiskLimits
from thesis_system.domain.ticket import Objection, Structure
from thesis_system.errors import ExecutionDisabledError, RiskLimitError


def position_notional(price: float, quantity: int, multiplier: int = 1) -> float:
    """Extend a quoted decimal price before converting to the domain's float type."""
    return float(Decimal(str(price)) * quantity * multiplier)


def reviewed_quantity(proposed: int, objections: list[Objection], limits: RiskLimits) -> int:
    quantity = proposed
    for objection in objections:
        if objection.severity == "fatal" and objection.disposition != "rebutted":
            return 0
        if objection.severity == "material" and objection.disposition == "unresolved":
            quantity = quantity * (100 - limits.material_haircut_pct) // 100
    return quantity


def max_loss(
    structure: Structure,
    limits: RiskLimits,
    *,
    debit: float = 0.0,
    share_notional: float = 0.0,
    fees: float = 0.0,
) -> float:
    """Loss counted against the per-idea limit.

    Long options and debit spreads count their full debit plus fees; shares count a fixed
    fraction of notional plus fees.
    """
    if structure == "shares":
        return share_notional * limits.share_loss_fraction + fees
    return debit + fees


def check_ticket_limits(
    structure: Structure, loss: float, equity: float, limits: RiskLimits
) -> None:
    if structure not in limits.allowed_structures:
        raise RiskLimitError(f"Structure {structure!r} is not allowed.")
    if not isfinite(loss) or loss < 0:
        raise RiskLimitError("Maximum loss must be finite and nonnegative.")
    if not isfinite(equity) or equity <= 0:
        raise RiskLimitError("Account equity must be positive.")
    cap = equity * limits.max_loss_pct_equity
    if loss > cap:
        raise RiskLimitError(f"Maximum loss {loss:,.2f} exceeds the per-idea cap {cap:,.2f}.")


def require_execution_enabled(execution: ExecutionConfig) -> None:
    if execution.kill_switch:
        raise ExecutionDisabledError("Kill switch is engaged.")
    if not execution.enabled:
        raise ExecutionDisabledError("Execution is disabled (recommend-only mode).")
