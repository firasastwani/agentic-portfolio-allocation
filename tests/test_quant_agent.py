from typing import cast

from langgraph.runtime import Runtime

from thesis_system.agents.quant import quant
from thesis_system.domain.quant import QuantResult
from thesis_system.graph.state import RunContext


def test_quant_persists_typed_blocked_result_without_saved_tools(store, risk) -> None:  # type: ignore[no-untyped-def]
    runtime = cast("Runtime[RunContext]", RuntimeStub(RunContext(store=store, risk=risk)))
    result = quant({"thesis_id": "thesis_test"}, runtime)

    saved = store.get_record("quant_result", result["quant_result_ids"][0], QuantResult)
    assert saved.status == "blocked"
    assert saved.tool_ids == []
    assert "No gate-passing" in saved.blocking_reason


class RuntimeStub:
    def __init__(self, context: RunContext) -> None:
        self.context = context
