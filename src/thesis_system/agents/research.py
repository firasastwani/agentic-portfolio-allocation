from langgraph.runtime import Runtime

from thesis_system.agents.evidence import collect
from thesis_system.graph.state import RunContext, RunState


def research(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    return collect("research", state, runtime)
