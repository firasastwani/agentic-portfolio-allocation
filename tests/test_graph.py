from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from thesis_system.config import RiskConfig
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.storage import Store


def _start(
    store: Store, risk: RiskConfig
) -> tuple[Any, RunnableConfig, RunContext, dict[str, Any]]:
    graph = build_graph(InMemorySaver())
    config: RunnableConfig = {"configurable": {"thread_id": "t1"}}
    context = RunContext(store=store, risk=risk)
    result = graph.invoke({"raw_thesis": "SNEX overreacted"}, config, context=context)
    return graph, config, context, result


def test_run_pauses_at_human_gate_with_persisted_draft_ticket(
    store: Store, risk: RiskConfig
) -> None:
    *_, result = _start(store, risk)
    assert "__interrupt__" in result
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket is not None
    assert ticket.decision.outcome == "wait"
    assert store.latest_approval(ticket.id) is None


@pytest.mark.parametrize(("answer", "approval"), [("reject", "rejected"), ("yes", "rejected")])
def test_anything_but_approve_rejects(
    store: Store, risk: RiskConfig, answer: str, approval: str
) -> None:
    graph, config, context, result = _start(store, risk)
    final = graph.invoke(Command(resume=answer), config, context=context)
    assert final["approval"] == approval
    assert store.latest_approval(result["ticket_id"]) == approval
    assert "placed" not in final


def test_approval_in_recommend_only_mode_places_nothing(store: Store, risk: RiskConfig) -> None:
    graph, config, context, result = _start(store, risk)
    final = graph.invoke(Command(resume="approve"), config, context=context)
    assert store.latest_approval(result["ticket_id"]) == "approved"
    assert final["placed"] == "not_placed"
