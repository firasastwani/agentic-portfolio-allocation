"""Research agent: filings, earnings materials, insider activity, and news; bull and bear
evidence per claim under the research protocol (plan section 19.2). Read-only. Stub until phase 3.
"""

from langgraph.runtime import Runtime

from thesis_system.graph.state import RunContext, RunState


def research(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return {"evidence_ids": []}
