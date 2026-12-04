"""Thesis run graph (plan section 4): parse, parallel reads, quant, critic, decision, ticket,
human gate, execution.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Checkpointer

from thesis_system.agents.critic import critique
from thesis_system.agents.decision import decide
from thesis_system.agents.macro import macro
from thesis_system.agents.orchestrator import (
    assemble_ticket,
    confirm_claims,
    human_gate,
    parse_thesis,
)
from thesis_system.agents.preflight import preflight, wait_decision
from thesis_system.agents.quant import quant
from thesis_system.agents.research import research
from thesis_system.graph.state import RunContext, RunState
from thesis_system.replay import ReplayCase

READ_ONLY_NODES = {
    "research": research,
    "macro": macro,
}


def _after_gate(state: RunState) -> str:
    return "record_review" if state.get("approval") == "approved" else END


def _record_review(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ticket_id = state["ticket_id"]
    if (
        runtime.context.store.latest_approval(ticket_id, now=runtime.context.review_clock())
        != "approved"
    ):
        raise PermissionError("Review requires a persisted ticket approval")
    runtime.context.store.audit("recommendation_reviewed", {"ticket_id": ticket_id})
    return {"placed": "not_placed"}


def build_graph(
    checkpointer: Checkpointer = None,
    *,
    review_claims: bool = False,
    replay: ReplayCase | None = None,
) -> CompiledStateGraph[RunState, RunContext, RunState, RunState]:
    g = StateGraph(RunState, context_schema=RunContext)

    def blocked(state: RunState, runtime: Runtime[RunContext]) -> RunState:
        return wait_decision(state, runtime, replay)

    g.add_node("preflight", preflight)
    g.add_node("blocked", blocked)
    g.add_node("parse_thesis", parse_thesis)
    for name, node in READ_ONLY_NODES.items():
        g.add_node(name, node)
    if replay is not None and replay.recorded_comparison is not None:

        def replay_or_settled_quant(state: RunState, runtime: Runtime[RunContext]) -> RunState:
            return (
                quant(state, runtime)
                if state.get("settled_analysis")
                else replay.replay_quant(state, runtime)
            )

        g.add_node("quant", replay_or_settled_quant)
    else:
        g.add_node("quant", quant)
    g.add_node("critic", critique)
    g.add_node("decision", decide)
    g.add_node("assemble_ticket", assemble_ticket)
    g.add_node("human_gate", human_gate)
    g.add_node("record_review", _record_review)

    g.add_edge(START, "parse_thesis")
    if review_claims:
        g.add_node("confirm_claims", confirm_claims)
        g.add_conditional_edges(
            "parse_thesis", lambda s: "preflight" if s.get("preflight_reason") else "confirm_claims"
        )
        g.add_conditional_edges(
            "confirm_claims",
            lambda state: "preflight" if state["claims_confirmed"] else "parse_thesis",
        )
    else:
        g.add_edge("parse_thesis", "preflight")
    g.add_conditional_edges(
        "preflight", lambda s: "blocked" if s["preflight_reason"] else list(READ_ONLY_NODES)
    )
    g.add_edge("blocked", "assemble_ticket")
    g.add_edge(list(READ_ONLY_NODES), "quant")
    g.add_edge("quant", "critic")
    g.add_edge("critic", "decision")
    g.add_edge("decision", "assemble_ticket")
    g.add_conditional_edges(
        "assemble_ticket", lambda s: END if s.get("closed_session") else "human_gate"
    )
    g.add_conditional_edges("human_gate", _after_gate)
    g.add_edge("record_review", END)

    return g.compile(checkpointer=checkpointer)
