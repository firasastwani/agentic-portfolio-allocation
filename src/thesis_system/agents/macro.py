"""Macro agent: rates, Fed path, inflation, credit spreads, sector context. Read-only.
Stub until phase 3.
"""

from langgraph.runtime import Runtime

from thesis_system.graph.state import RunContext, RunState


def macro(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return {"evidence_ids": []}
