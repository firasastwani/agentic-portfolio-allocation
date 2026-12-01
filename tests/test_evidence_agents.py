from typing import cast

from langgraph.runtime import Runtime

from thesis_system.agents.macro import macro
from thesis_system.agents.research import research
from thesis_system.domain.evidence import EvidenceCollectionResult
from thesis_system.graph.state import RunContext


class RuntimeStub:
    def __init__(self, context: RunContext) -> None:
        self.context = context


def test_offline_evidence_agents_persist_typed_blocked_results(store, risk) -> None:  # type: ignore[no-untyped-def]
    runtime = cast("Runtime[RunContext]", RuntimeStub(RunContext(store=store, risk=risk)))
    research_state = research({"thesis_id": "thesis_test"}, runtime)
    macro_state = macro({"thesis_id": "thesis_test"}, runtime)

    research_result = store.get_record(
        "evidence_collection", research_state["research_result_id"], EvidenceCollectionResult
    )
    macro_result = store.get_record(
        "evidence_collection", macro_state["macro_result_id"], EvidenceCollectionResult
    )
    assert (research_result.agent, research_result.status) == ("research", "blocked")
    assert (macro_result.agent, macro_result.status) == ("macro", "blocked")
