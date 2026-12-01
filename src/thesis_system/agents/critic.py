"""Critic agent: argues against the thesis and the proposed trade. Its objections feed the
decision agent in full; it is never the end of the line (plan section 3.2). Stub until phase 4.
"""

from langgraph.runtime import Runtime

from thesis_system.graph.state import RunContext, RunState


def critique(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return {"objection_ids": []}
