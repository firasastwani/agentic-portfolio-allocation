"""Portfolio agent: holdings, cost basis, exposure, and overlap with the new idea.
Read-only account tools. Stub until phase 3.
"""

from langgraph.runtime import Runtime

from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def portfolio(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    source = runtime.context.portfolio_source
    if source is None:
        return {}
    store = runtime.context.store
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    try:
        if len(thesis.tickers) != 1:
            raise ValueError("Ambiguous universe")
        record = source(thesis.tickers[0])
        if record.ticker != thesis.tickers[0]:
            raise ValueError("Portfolio context ticker mismatch")
    except (OSError, ValueError, KeyError, TypeError):
        store.audit("portfolio_unavailable", {"thesis_id": thesis.id})
        return {}
    record_id = new_id("portfolio")
    store.put_record("portfolio", record_id, record)
    return {"portfolio_snapshot_id": record_id}
