"""Decision agent: disposes of every objection and reaches an outcome (plan section 11).
Stub until phase 4: always waits, since no analysis has run.
"""

from langgraph.runtime import Runtime
from pydantic import ValidationError

from thesis_system.domain.evidence import ResearchEvidence
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.quant import QuantResult, ShareComparison
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import Decision, Objection
from thesis_system.errors import RiskLimitError
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.risk import check_ticket_limits, max_loss


def _review_shares(state: RunState, runtime: Runtime[RunContext]) -> ShareComparison | None:
    store = runtime.context.store
    if not state.get("claims_confirmed") or len(state.get("quant_result_ids", [])) != 1:
        return None
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    if thesis.direction != "bullish" or not thesis.claims:
        return None
    result = store.get_record("quant_result", state["quant_result_ids"][0], QuantResult)
    snapshot_id = state.get("market_snapshot_id")
    portfolio_id = state.get("portfolio_snapshot_id")
    if not snapshot_id or not portfolio_id or result.status != "complete":
        return None
    if result.thesis_id != thesis.id or result.snapshot_id != snapshot_id:
        return None
    snapshot = store.get_record("market_snapshot", snapshot_id, MarketSnapshot)
    report = store.get_record("market_validation", snapshot_id, MarketDataValidationReport)
    portfolio = store.get_record("portfolio", portfolio_id, PortfolioContext)
    if (
        report.snapshot_id != snapshot_id
        or report.snapshot_issues
        or portfolio.has_overlap
        or portfolio.ticker != snapshot.ticker
        or thesis.tickers != [snapshot.ticker]
    ):
        return None
    evidence = [
        store.get_record("evidence", eid, ResearchEvidence) for eid in state.get("evidence_ids", [])
    ]
    supported = {
        e.claim_id
        for e in evidence
        if e.kind == "fact"
        and e.direction == "supports"
        and e.source_tier == "primary"
        and e.published_at is not None
        and e.published_at <= e.retrieved_at.date()
    }
    if any(claim.id not in supported for claim in thesis.claims):
        return None
    try:
        proposal = ShareComparison.model_validate(result.outputs.get("share_comparison"))
        if proposal.ticker != snapshot.ticker or proposal.limit_price != snapshot.underlying.ask:
            return None
        limits = runtime.context.risk.limits
        notional = proposal.limit_price * proposal.quantity
        if notional + proposal.fees > portfolio.equity:
            return None
        loss = max_loss("shares", limits, share_notional=notional, fees=proposal.fees)
        check_ticket_limits("shares", loss, portfolio.equity, limits)
    except (ValidationError, RiskLimitError, OverflowError):
        return None
    return proposal


def decide(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    store = runtime.context.store
    objections = [
        store.get_record("objection", oid, Objection) for oid in state.get("objection_ids", [])
    ]
    ledger = [
        objection.model_copy(
            update={
                "disposition": "unresolved",
                "rationale": f"Await evidence addressing {objection.target} before recommendation.",
            }
        )
        for objection in objections
    ]
    proposal = None if ledger else _review_shares(state, runtime)
    decision = Decision(
        id=new_id("decision"),
        outcome="proceed" if proposal else "wait",
        share_comparison=proposal,
        evidence_ids=sorted(state.get("evidence_ids", [])),
        objections=ledger,
        what_would_change_mind=proposal.change_mind
        if proposal
        else (
            " ".join(item.text for item in ledger)
            or "A supported, risk-checked proposal is required."
        ),
        model="deterministic-share-review",
        prompt_version="decision.shares.v1",
    )
    store.put_record("decision", decision.id, decision)
    return {"decision_id": decision.id}
