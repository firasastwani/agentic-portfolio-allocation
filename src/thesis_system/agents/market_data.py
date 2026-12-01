"""Market-data graph node: deterministic collection and validation before downstream reasoning."""

from langgraph.runtime import Runtime

from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState


class MarketDataValidationFailed(RuntimeError):
    """Raised before reasoning when a primary market-data snapshot is unusable."""


def _ticker_from_thesis(thesis: Thesis) -> str:
    """The currently supported primary-source collector handles one validated underlying."""
    if len(thesis.tickers) != 1:
        raise MarketDataValidationFailed(
            "The parsed thesis must identify exactly one ticker before market data can be "
            "collected."
        )
    return thesis.tickers[0]


def fetch_market_data(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    pipeline = runtime.context.market_data
    if pipeline is None:
        # Unit-test and offline contexts do not configure provider credentials. The interactive app
        # always supplies the pipeline, so production runs cannot reach downstream reasoning here.
        return {}
    thesis = runtime.context.store.get_record("thesis", state["thesis_id"], Thesis)
    ticker = _ticker_from_thesis(thesis)
    collected = pipeline.collect(ticker, purpose="analysis")
    runtime.context.store.put_record("market_snapshot", collected.snapshot.id, collected.snapshot)
    runtime.context.store.put_record("market_validation", collected.snapshot.id, collected.report)
    runtime.context.store.audit(
        "market_data_collected",
        {
            "snapshot_id": collected.snapshot.id,
            "ticker": ticker,
            "market_is_open": collected.session.market_is_open,
            "usable_contract_count": len(collected.report.usable_contract_symbols),
        },
    )
    if not collected.report.usable_for_pricing:
        issue_codes = ", ".join(issue.code for issue in collected.report.snapshot_issues)
        raise MarketDataValidationFailed(f"Market-data validation failed: {issue_codes}")
    return {"market_snapshot_id": collected.snapshot.id}
