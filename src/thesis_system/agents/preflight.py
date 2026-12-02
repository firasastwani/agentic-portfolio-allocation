"""Host-side eligibility checks before any analytical fan-out."""

from collections import defaultdict
from itertools import combinations

from langgraph.runtime import Runtime

from thesis_system.agents.filings import filing_evidence
from thesis_system.agents.market_data import fetch_market_data
from thesis_system.agents.portfolio import portfolio
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import Decision, Objection
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.replay import ReplayCase
from thesis_system.verticals import vertical_debit, vertical_structure


def eligibility(state: RunState, ctx: RunContext, *, analysis_only: bool = False) -> str:
    store = ctx.store
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    snapshot = store.get_record("market_snapshot", state["market_snapshot_id"], MarketSnapshot)
    report = store.get_record("market_validation", snapshot.id, MarketDataValidationReport)
    if (
        analysis_only
        and state.get("closed_session")
        and report.analysis_only
        and report.settled_close
    ):
        return ""
    if state.get("portfolio_status") == "stale":
        return "Portfolio data is stale or future-dated. Refresh positions before analysis."
    pid = state.get("portfolio_snapshot_id")
    if not pid or state.get("portfolio_status") == "unavailable":
        return "Current portfolio data is unavailable. Refresh positions before analysis."
    account = store.get_record("portfolio", pid, PortfolioContext)
    now = ctx.review_clock()
    limits = ctx.risk.limits
    if not 0 <= (now - account.retrieved_at).total_seconds() <= limits.portfolio_max_age_seconds:
        return "Portfolio data is stale or future-dated. Refresh positions before analysis."
    if account.has_overlap:
        return "The current portfolio already overlaps this idea. Review the existing exposure."
    if not ctx.market_data or not ctx.market_data.current_for_pricing(snapshot, now):
        return "Current pricing is unavailable. Refresh the quote and chain during market hours."
    allowed = limits.allowed_structures
    cap = account.equity * limits.max_loss_pct_equity
    if (
        thesis.direction == "bullish"
        and "shares" in allowed
        and snapshot.underlying.ask * limits.share_loss_fraction <= cap
    ):
        return ""
    rights = {"bullish": "call", "bearish": "put"}
    eligible = set(report.usable_contract_symbols) & ctx.market_data.pricing_symbols(snapshot, now)
    groups = defaultdict(list)
    for q in snapshot.option_chain:
        if (
            q.contract_symbol not in eligible
            or q.right != rights.get(thesis.direction)
            or not q.multiplier
            or q.implied_volatility is None
            or q.expiry <= now.date()
        ):
            continue
        if f"long_{q.right}" in allowed and q.ask * q.multiplier <= cap:
            return ""
        if vertical_structure(q.right) in allowed:
            groups[q.right, q.expiry, q.multiplier].append(q)
    for (right, _, multiplier), quotes in groups.items():
        for long, short in combinations(
            sorted(quotes, key=lambda q: q.strike, reverse=right == "put"), 2
        ):
            debit = vertical_debit(long, short, limits.vertical_fee_per_leg)
            if debit is not None and debit * multiplier + 2 * limits.vertical_fee_per_leg <= cap:
                return ""
    return "No permitted structure meets direction, liquidity and minimum-unit loss limits."


def preflight(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx = runtime.context
    reason = state.get("preflight_reason")
    if reason:
        return {"preflight_reason": reason}
    if not ctx.risk.limits.allowed_structures:
        return {"preflight_reason": "Risk policy permits no instrument structures."}
    updates = fetch_market_data(state, runtime)
    if updates.get("preflight_reason"):
        return updates
    updates.update(portfolio(state, runtime))
    updates["preflight_reason"] = eligibility(
        {**state, **updates}, ctx, analysis_only=bool(updates.get("settled_analysis"))
    )
    if not updates["preflight_reason"] and ctx.macro_source:
        thesis = ctx.store.get_record("thesis", state["thesis_id"], Thesis)
        try:
            profile = ctx.macro_source(thesis)
            profile.validate_for(thesis, ctx.review_clock())
        except OSError:
            updates["preflight_reason"] = "Refresh unavailable macro observations."
        except ValueError as error:
            updates["preflight_reason"] = str(error)
        else:
            rid = new_id("macro_profile")
            ctx.store.put_record("macro_profile", rid, profile)
            updates["macro_profile_id"] = rid
    return updates


def wait_decision(
    state: RunState, runtime: Runtime[RunContext], replay: ReplayCase | None
) -> RunState:
    ctx = runtime.context
    reason = state["preflight_reason"]
    thesis = ctx.store.get_record("thesis", state["thesis_id"], Thesis)
    evidence = []
    objections = [
        Objection(
            id=new_id("objection"),
            text=reason,
            severity="fatal",
            target=thesis.id,
            disposition="unresolved",
            rationale=reason,
        )
    ]
    # Keep supplied filing exhibits and unanswered claims visible on retrospective replays.
    if replay and replay.frozen_filings:
        for row in filing_evidence(replay.frozen_filings, thesis, replay.observed_at):
            saved = row.model_copy(update={"id": new_id("evidence")})
            ctx.store.put_record("evidence", saved.id, saved)
            evidence.append(saved)
        supported = {item.claim_id for item in evidence if item.direction == "supports"}
        for claim in thesis.claims:
            if claim.id not in supported:
                objections.append(
                    Objection(
                        id=new_id("objection"),
                        text=claim.statement,
                        severity="material",
                        target=claim.id,
                        disposition="unresolved",
                        rationale="Supplied filings do not establish this claim.",
                    )
                )
    for objection in objections:
        ctx.store.put_record("objection", objection.id, objection)
    decision = Decision(
        id=new_id("decision"),
        outcome="wait",
        objections=objections,
        what_would_change_mind=reason,
        model="deterministic-preflight",
        prompt_version="preflight.v1",
        evidence_ids=[e.id for e in evidence],
    )
    ctx.store.put_record("decision", decision.id, decision)
    ctx.store.audit(
        "preflight_blocked",
        dict(
            thesis_id=thesis.id,
            decision_id=decision.id,
            reason=reason,
            skipped=["research", "macro", "quant", "critic", "decision"],
        ),
    )
    updates: RunState = {
        "decision_id": decision.id,
        "objection_ids": [o.id for o in objections],
        "evidence_ids": decision.evidence_ids,
    }
    if state.get("closed_session"):
        updates["assessment_status"] = "unavailable"
    return updates
