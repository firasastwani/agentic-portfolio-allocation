"""Deterministic manual preview using an independently recorded offline pricing reference."""

import hashlib
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from thesis_system.config import MarketDataValidationConfig, RiskLimits
from thesis_system.domain.ladder import ManualLadder, ReplayPriceReference, WalkPolicy
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.ticket import Ticket
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.market_data.validation import MarketDataValidator
from thesis_system.verticals import vertical_debit


def snapshot_digest(snapshot: MarketSnapshot) -> str:
    # The host allocates a new persistence ID when it imports the recorded quote.
    return hashlib.sha256(snapshot.model_dump_json(exclude={"id"}).encode()).hexdigest()


def manual_preview(
    ticket: Ticket,
    snapshot: MarketSnapshot,
    reference: ReplayPriceReference,
    limits: RiskLimits,
    validation: MarketDataValidationConfig,
    now: datetime,
    policy: WalkPolicy,
    portfolio_deadline: datetime,
    previous: ManualLadder | None = None,
) -> ManualLadder:
    option = ticket.decision.vertical_comparison or ticket.decision.option_comparison
    proposal = option or ticket.decision.share_comparison
    if not (
        proposal
        and ticket.structure
        and ticket.quantity
        and ticket.quantity > 0
        and ticket.quantity.is_integer()
        and ticket.max_loss
        and ticket.equity_at_ticket
        and ticket.limit_price
        and ticket.ticker == snapshot.ticker
        and ticket.decision.outcome in {"proceed", "proceed_modified"}
    ):
        return ManualLadder(reason="No reviewed buy quantity, price and loss budget.")
    vertical = ticket.decision.vertical_comparison
    symbols = [option.contract_symbol] if option else [snapshot.ticker]
    if vertical:
        symbols.append(vertical.short_symbol)
    if reference.snapshot_hash != snapshot_digest(snapshot) or reference.symbols != symbols:
        return ManualLadder(
            reason="Fair cap and tick do not match this exact quote and instrument."
        )
    if now >= portfolio_deadline:
        return ManualLadder(reason="Portfolio used for reviewed size has expired.")
    if not 0 <= (now - reference.as_of).total_seconds() < validation.live_max_age_seconds:
        return ManualLadder(reason="Fair cap and tick reference is stale or future dated.")
    session = UsEquityMarketCalendar().session_at(now.replace(second=0, microsecond=0))
    report = MarketDataValidator(validation).validate(
        snapshot, now=now, market_is_open=session.market_is_open, purpose="pricing"
    )
    if not session.market_is_open or not report.usable_for_pricing:
        return ManualLadder(reason="Underlying quote is stale, invalid or outside the session.")
    under = snapshot.underlying
    quote_as_of = under.provenance.as_of
    bid, ask = Decimal(str(under.bid)), Decimal(str(under.ask))
    spot = (bid + ask) / 2
    multiplier = 1
    if option:
        rows = [q for q in snapshot.option_chain if q.contract_symbol in symbols]
        quotes = {q.contract_symbol: q for q in rows}
        if (
            len(rows) != len(symbols)
            or set(quotes) != set(symbols)
            or any(
                q.contract_symbol not in report.usable_contract_symbols
                or q.expiry != option.expiry
                or q.expiry <= now.date()
                or q.right != option.right
                or q.multiplier != option.multiplier
                or q.provenance.retrieved_at > now
                for q in rows
            )
        ):
            return ManualLadder(reason="Missing, expired, stale or mismatched contract quote.")
        long = quotes[option.contract_symbol]
        quote_as_of = min(quote_as_of, *(row.provenance.as_of for row in rows))
        if long.strike != option.strike:
            return ManualLadder(reason="Long strike differs from the reviewed contract.")
        bid, ask = Decimal(str(long.bid)), Decimal(str(long.ask))
        multiplier = option.multiplier
        if vertical:
            short = quotes[vertical.short_symbol]
            if (
                short.strike != vertical.short_strike
                or vertical_debit(long, short, limits.vertical_fee_per_leg) is None
            ):
                return ManualLadder(reason="Vertical legs do not form an eligible debit package.")
            bid -= Decimal(str(short.ask))
            ask -= Decimal(str(short.bid))
    if under.provenance.retrieved_at > now or not 0 < bid < ask:
        return ManualLadder(reason="Quote is unavailable or has no positive two-sided spread.")
    quantity = int(ticket.quantity)
    fees = max(Decimal(str(proposal.fees)), reference.fees_per_unit * quantity)
    if vertical:
        fees = max(fees, Decimal(str(limits.vertical_fee_per_leg)) * 2 * quantity)
    units = Decimal(quantity * multiplier)
    budget = min(
        Decimal(str(ticket.max_loss)),
        Decimal(str(ticket.equity_at_ticket)) * Decimal(str(limits.max_loss_pct_equity)),
    )
    if ticket.comparison_provenance:
        budget = min(budget, Decimal(str(ticket.comparison_provenance.max_loss_usd)))
    factor = Decimal(1) if option else Decimal(str(limits.share_loss_fraction))
    cap = min(
        ask,
        reference.fair_upper,
        Decimal(str(ticket.limit_price)),
        (budget - fees) / (units * factor),
        (Decimal(str(ticket.equity_at_ticket)) - fees) / units,
    )
    tick = reference.tick
    if vertical:
        width = abs(Decimal(str(vertical.short_strike)) - Decimal(str(vertical.strike)))
        profitable_ticks = ((width - fees / units) / tick).to_integral_value(
            rounding=ROUND_CEILING
        ) - 1
        cap = min(cap, profitable_ticks * tick)
    initial_spot = spot
    used = 0
    start = (bid + ask) / 2
    if previous is not None:
        if (
            previous.reason
            or previous.ceiling is None
            or previous.initial_spot is None
            or not previous.as_of
            or not previous.reference
            or previous.quantity != quantity
            or previous.reference.symbols != symbols
            or previous.policy != policy
            or previous.reference.tick != tick
            or previous.portfolio_deadline != portfolio_deadline
        ):
            return ManualLadder(reason="The prior ladder cannot be continued.")
        if len(previous.prices) < 2 or previous.used + 1 >= policy.attempts:
            return ManualLadder(
                reason=f"Attempts exhausted; no fill reported. Last quote {bid}/{ask}. "
                "Cancel any outstanding manual limit. Review a liquid strike, single leg or shares."
            )
        if (
            now - previous.as_of
        ).total_seconds() < policy.interval_seconds or now.date() != ticket.created_at.date():
            return ManualLadder(
                reason="Wait interval or DAY session boundary prevents continuation."
            )
        initial_spot = previous.initial_spot
        if abs(spot - initial_spot) > initial_spot * policy.underlying_stop_fraction:
            return ManualLadder(reason="Underlying moved beyond the reviewed range; revalidate.")
        cap = min(cap, previous.ceiling)
        used = previous.used + 1
        if (bid, ask) == (previous.bid, previous.ask):
            start = previous.prices[1]
    ceiling = (cap / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
    if ceiling <= 0 or ceiling < bid:
        return ManualLadder(
            reason=f"No trade: no valid buy tick inside the cap at quote {bid}/{ask}."
        )
    start = min(ceiling, (start / tick).to_integral_value(rounding=ROUND_FLOOR) * tick)
    start = max(start, (bid / tick).to_integral_value(rounding=ROUND_CEILING) * tick)
    step = (
        max(
            Decimal(1),
            ((ask - bid) * policy.spread_fraction / tick).to_integral_value(rounding=ROUND_CEILING),
        )
        * tick
    )
    prices = [start]
    while len(prices) + used < policy.attempts and prices[-1] < ceiling:
        prices.append(min(ceiling, prices[-1] + step))
    return ManualLadder(
        prices=prices,
        ceiling=ceiling,
        policy=policy,
        quantity=quantity,
        total_fees=fees,
        bid=bid,
        ask=ask,
        reference=reference,
        used=used,
        initial_spot=initial_spot,
        as_of=now,
        quote_as_of=quote_as_of,
        portfolio_deadline=portfolio_deadline,
    )
