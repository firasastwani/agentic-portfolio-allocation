from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from thesis_system.agents.thesis_parser import ThesisParse
from thesis_system.config import RiskConfig
from thesis_system.domain import DataProvenance, MarketSnapshot, UnderlyingQuote
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.market_data.pipeline import CollectedMarketData, MarketDataPipeline
from thesis_system.market_data.session import UsEquitySession
from thesis_system.market_data.validation import MarketDataValidationReport, ValidationIssue
from thesis_system.storage import Store


class _StaticParser:
    model_name = "test-parser"

    def parse(self, raw_thesis: str) -> ThesisParse:
        return ThesisParse(tickers=["SNEX"], direction="bullish", horizon="one month")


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


def test_review_binding_and_expiry(store: Store, risk: RiskConfig) -> None:
    *_, result = _start(store, risk)
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket
    now = datetime.now(UTC)
    expires = now + timedelta(seconds=20)
    modified = ticket.model_copy(update={"quantity": 10.0})
    with pytest.raises(ValueError, match="exact persisted ticket"):
        store.record_approval(modified, "approved", expires, now=now)
    assert store.latest_approval(ticket.id, now=now) is None
    store.record_approval(ticket, "approved", expires, now=now)
    assert store.latest_approval(ticket.id, now=now) == "approved"
    assert store.latest_approval(ticket.id, now=expires) is None
    assert store.latest_review(ticket.id) == "approved"
    with store._connect() as conn:
        conn.execute("UPDATE approval SET expires_at=NULL")
    assert store.latest_approval(ticket.id, now=now) is None
    with store._connect() as conn:
        conn.execute("UPDATE approval SET expires_at=?", (expires.isoformat(),))
        conn.execute("UPDATE ticket SET body=?", (modified.model_dump_json(),))
    assert store.latest_approval(ticket.id, now=now) is None


class _InvalidMarketData:
    def collect(self, ticker: str, *, purpose: str) -> CollectedMarketData:
        assert (ticker, purpose) == ("SNEX", "pricing")
        at = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
        snapshot = MarketSnapshot(
            id="snapshot_invalid",
            ticker=ticker,
            underlying=UnderlyingQuote(
                symbol=ticker,
                bid=0,
                ask=0,
                provenance=DataProvenance(
                    source="webull", retrieved_at=at, as_of=at, freshness="live"
                ),
            ),
        )
        return CollectedMarketData(
            snapshot=snapshot,
            report=MarketDataValidationReport(
                snapshot_id=snapshot.id,
                snapshot_issues=[
                    ValidationIssue(
                        code="underlying_zero_bid", level="error", message="invalid fixture"
                    )
                ],
            ),
            session=UsEquitySession(True, at.date(), at, at),
        )


def test_invalid_market_snapshot_persists_wait_before_research(
    store: Store, risk: RiskConfig
) -> None:
    graph = build_graph(InMemorySaver())
    context = RunContext(
        store=store,
        risk=risk,
        market_data=cast("MarketDataPipeline", _InvalidMarketData()),
        thesis_parser=_StaticParser(),
    )

    result = graph.invoke(
        {"raw_thesis": "SNEX overreacted"},
        {"configurable": {"thread_id": "invalid-market-data"}},
        context=context,
    )
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket and ticket.decision.outcome == "wait"
    assert "underlying_zero_bid" in ticket.decision.what_would_change_mind
    assert not {"research_result_id", "macro_result_id", "quant_result_ids"} & result.keys()
    assert store.get_record("market_snapshot", "snapshot_invalid", MarketSnapshot).ticker == "SNEX"
