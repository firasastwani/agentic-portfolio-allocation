"""Thesis run graph (plan section 4): parse, parallel reads, quant, critic, decision, ticket,
human gate, execution.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

from thesis_system.agents.critic import critique
from thesis_system.agents.decision import decide
from thesis_system.agents.execution import execute
from thesis_system.agents.macro import macro
from thesis_system.agents.market_data import fetch_market_data
from thesis_system.agents.orchestrator import assemble_ticket, human_gate, parse_thesis
from thesis_system.agents.portfolio import portfolio
from thesis_system.agents.quant import quant
from thesis_system.agents.research import research
from thesis_system.graph.state import RunContext, RunState

READ_ONLY_NODES = {
    "market_data": fetch_market_data,
    "research": research,
    "macro": macro,
    "portfolio": portfolio,
}


def _after_gate(state: RunState) -> str:
    return "execution" if state.get("approval") == "approved" else END


def build_graph(
    checkpointer: Checkpointer = None,
) -> CompiledStateGraph[RunState, RunContext, RunState, RunState]:
    g = StateGraph(RunState, context_schema=RunContext)

    g.add_node("parse_thesis", parse_thesis)
    for name, node in READ_ONLY_NODES.items():
        g.add_node(name, node)
    g.add_node("quant", quant)
    g.add_node("critic", critique)
    g.add_node("decision", decide)
    g.add_node("assemble_ticket", assemble_ticket)
    g.add_node("human_gate", human_gate)
    g.add_node("execution", execute)

    g.add_edge(START, "parse_thesis")
    for name in READ_ONLY_NODES:
        g.add_edge("parse_thesis", name)
    g.add_edge(list(READ_ONLY_NODES), "quant")
    g.add_edge("quant", "critic")
    g.add_edge("critic", "decision")
    g.add_edge("decision", "assemble_ticket")
    g.add_edge("assemble_ticket", "human_gate")
    g.add_conditional_edges("human_gate", _after_gate)
    g.add_edge("execution", END)

    return g.compile(checkpointer=checkpointer)
