"""Quant agent: searches its tool library, builds and gates missing tools, and runs them in the
Docker sandbox (plan section 7). It never ships human-written quant code. Stub until phase 2.
"""

from langgraph.runtime import Runtime

from thesis_system.graph.state import RunContext, RunState


def quant(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return {"quant_result_ids": []}
