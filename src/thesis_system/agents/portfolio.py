"""Portfolio agent: holdings, cost basis, exposure, and overlap with the new idea.
Read-only account tools. Stub until phase 3.
"""

from langgraph.runtime import Runtime

from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def portfolio(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    source = runtime.context.portfolio_source
    if source is None:
        return {"portfolio_status": "unavailable"}
    store = runtime.context.store
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    try:
        if len(thesis.tickers) != 1:
            raise ValueError("Ambiguous universe")
        supplied = source(thesis.tickers[0])
        record = PortfolioContext.model_validate(supplied.model_dump())
        if record.ticker != thesis.tickers[0]:
            raise ValueError("Portfolio context ticker mismatch")
    except Exception as error:  # Account adapters can raise provider-specific errors.
        store.audit(
            "portfolio_unavailable",
            {"thesis_id": thesis.id, "error_type": type(error).__name__},
        )
        return {"portfolio_status": "unavailable"}
    age = (runtime.context.review_clock() - record.retrieved_at).total_seconds()
    if not 0 <= age <= runtime.context.risk.limits.portfolio_max_age_seconds:
        return {"portfolio_status": "stale"}
    record_id = new_id("portfolio")
    store.put_record("portfolio", record_id, record)
    return {
        "portfolio_snapshot_id": record_id,
        "portfolio_status": "overlap" if record.has_overlap else "available",
    }
