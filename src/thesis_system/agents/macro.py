from langgraph.runtime import Runtime

from thesis_system.agents.evidence import collect
from thesis_system.graph.state import RunContext, RunState


def macro(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return collect("macro", state, runtime)
