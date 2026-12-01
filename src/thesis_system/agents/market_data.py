"""Market data agent: owns every data feed; returns timestamped, source-tagged data.

Validation (plan section 8.3) runs inside its fetch tools, so rejected data never reaches it.
Stub until phase 1.
"""

from langgraph.runtime import Runtime

from thesis_system.graph.state import RunContext, RunState


def fetch_market_data(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return {}
