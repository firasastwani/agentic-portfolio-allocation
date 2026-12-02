"""Market-data graph node: deterministic collection and validation before downstream reasoning."""

import re

from langgraph.runtime import Runtime

from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.market_data.pipeline import ClosedSnapshotUnavailable


class MarketDataValidationFailed(RuntimeError):
    """Raised before reasoning when a primary market-data snapshot is unusable."""


def _ticker_from_thesis(thesis: Thesis) -> str:
    """The currently supported primary-source collector handles one validated underlying."""
    if len(thesis.tickers) != 1:
        raise MarketDataValidationFailed(
            "The parsed thesis must identify exactly one ticker before market data can be "
            "collected."
        )
    ticker = thesis.tickers[0]
    if thesis.asset_class == "unsupported" or not re.fullmatch(r"[A-Z]{1,5}", ticker):
        raise MarketDataValidationFailed(
            "Unsupported underlying or ticker. Supply a US equity or ETF ticker."
        )
    return ticker


def fetch_market_data(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx = runtime.context
    thesis = ctx.store.get_record("thesis", state["thesis_id"], Thesis)
    try:
        ticker = _ticker_from_thesis(thesis)
    except MarketDataValidationFailed as error:
        return {"preflight_reason": str(error)}
    if not ctx.market_data:
        return {"preflight_reason": "Market snapshot unavailable. Refresh market data."}
    try:
        collected = ctx.market_data.collect(ticker, purpose="pricing")
    except ClosedSnapshotUnavailable:
        return {"closed_session": True, "preflight_reason": "Market snapshot unavailable."}
    except Exception as error:
        # Provider SDKs have different exception types. Never expose their raw payloads.
        return {"preflight_reason": f"Refresh unavailable market data ({type(error).__name__})."}
    snapshot, report = collected.snapshot, collected.report
    if snapshot.ticker != ticker or report.snapshot_id != snapshot.id:
        return {"preflight_reason": "Market snapshot identity mismatch. Refresh market data."}
    ctx.store.put_record("market_snapshot", snapshot.id, snapshot)
    ctx.store.put_record("market_validation", snapshot.id, report)
    updates: RunState = {"market_snapshot_id": snapshot.id}
    ctx.store.audit(
        "market_data_collected",
        dict(
            thesis_id=thesis.id,
            snapshot_id=snapshot.id,
            ticker=snapshot.ticker,
            market_is_open=collected.session.market_is_open,
            usable_contract_count=len(report.usable_contract_symbols),
        ),
    )
    if not collected.session.market_is_open:
        updates["closed_session"] = True
        if not report.settled_close:
            updates["preflight_reason"] = "Verified regular-session close unavailable for analysis."
            return updates
        updates["settled_analysis"] = True
    elif not report.usable_for_pricing:
        issues = ", ".join(i.code for i in report.snapshot_issues) or "market closed"
        updates["preflight_reason"] = f"Refresh market data before analysis ({issues})."
        return updates
    try:
        ctx.market_data.verified_archive_hash(snapshot, report)
    except (KeyError, OSError, ValueError):
        return {
            **updates,
            "preflight_reason": "Market archive unavailable or inconsistent. Refresh market data.",
        }
    return updates
