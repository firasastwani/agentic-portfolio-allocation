from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import NoReturn, cast

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.conftest import REPO_ROOT
from thesis_system.agents.thesis_parser import ThesisParse
from thesis_system.config import RiskConfig, load_app_config
from thesis_system.graph import build
from thesis_system.graph.state import RunContext
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("ambiguous", "ticker"),
        ("unsupported", "underlying"),
        ("invalid", "ticker"),
        ("source", "market data"),
        ("old_quote", "stale_live_quote"),
        ("no_policy", "permits no"),
        ("illiquid", "liquidity"),
        ("overlap", "overlaps"),
        ("portfolio_age", "positions"),
    ],
)
def test_preflight_skips_analytical_calls(
    tmp_path: Path,
    store: Store,
    risk: RiskConfig,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    reason: str,
) -> None:
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/supported_shares.json").read_bytes()
    )
    if fault == "ambiguous":
        case.parsed.tickers.append("MSFT")
    elif fault == "unsupported":
        case.parsed.asset_class = "unsupported"
    elif fault == "old_quote":
        case.snapshot.underlying.provenance.as_of -= timedelta(days=1)
    elif fault == "overlap":
        case.portfolio.has_overlap = True
    elif fault == "portfolio_age":
        case.portfolio.retrieved_at -= timedelta(days=1)
    elif fault in {"no_policy", "illiquid"}:
        allowed = frozenset() if fault == "no_policy" else frozenset({"long_call"})
        risk = risk.model_copy(
            update={"limits": risk.limits.model_copy(update={"allowed_structures": allowed})}
        )
    cfg = load_app_config(REPO_ROOT / "config/app.toml")
    ctx = replay_context(
        RunContext(store=store, risk=risk), case, tmp_path, cfg.market_data.validation
    )
    unexpected = []

    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        unexpected.append("called")
        raise AssertionError("unexpected downstream call")

    class InvalidParser:
        model_name = "fixture"

        def parse(self, raw_thesis: str) -> ThesisParse:
            return ThesisParse(direction="bullish", horizon="month", tickers=["BAD!"])

    if fault == "invalid":
        ctx = replace(ctx, thesis_parser=InvalidParser())
    if fault in {"invalid", "ambiguous", "unsupported", "no_policy"}:
        assert ctx.market_data
        monkeypatch.setattr(ctx.market_data, "collect", forbidden)
    elif fault == "source":
        ctx = replace(ctx, market_data=None)
    if fault not in {"illiquid", "overlap", "portfolio_age"}:
        ctx = replace(ctx, portfolio_source=forbidden)
    ctx = replace(ctx, evidence_source=forbidden, quant_author=forbidden)
    for name in ("research", "macro"):
        monkeypatch.setitem(build.READ_ONLY_NODES, name, forbidden)
    for name in ("quant", "critique", "decide"):
        monkeypatch.setattr(build, name, forbidden)
    graph = build.build_graph(InMemorySaver(), review_claims=True)
    from langchain_core.runnables import RunnableConfig

    config: RunnableConfig = {"configurable": {"thread_id": fault}}
    result = graph.invoke({"raw_thesis": case.raw_thesis}, config, context=ctx)
    if "ticket_id" not in result:
        result = graph.invoke(Command(resume="confirm"), config, context=ctx)
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket and ticket.decision.outcome == "wait" and ticket.structure is None
    assert reason in ticket.decision.what_would_change_mind
    assert not unexpected
    assert not ticket.quant_result_ids


def test_shared_store_rejects_foreign_claim_and_collection(
    tmp_path: Path, store: Store, risk: RiskConfig
) -> None:
    from langchain_core.runnables import RunnableConfig

    from thesis_system.agents.evidence import claim_evidence
    from thesis_system.domain.thesis import Thesis
    from thesis_system.graph.state import RunState

    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/supported_shares.json").read_bytes()
    )
    config = load_app_config(REPO_ROOT / "config/app.toml")
    ctx = replay_context(
        RunContext(store=store, risk=risk), case, tmp_path, config.market_data.validation
    )
    graph = build.build_graph(InMemorySaver(), review_claims=True, replay=case)

    def start(thread: str) -> RunState:
        cfg: RunnableConfig = {"configurable": {"thread_id": thread}}
        graph.invoke({"raw_thesis": case.raw_thesis}, cfg, context=ctx)
        return cast(RunState, graph.invoke(Command(resume="confirm"), cfg, context=ctx))

    first, other = start("first"), start("other")
    thesis = store.get_record("thesis", first["thesis_id"], Thesis)
    own = {thesis.claims[0].id}
    assert {r.claim_id for r in claim_evidence(store, first, thesis, own)} == own
    with pytest.raises(ValueError, match="outside active thesis"):
        claim_evidence(store, first, thesis, {"another-claim"})
    with pytest.raises(ValueError, match="collection outside active thesis"):
        claim_evidence(
            store, {**first, "research_result_id": other["research_result_id"]}, thesis, own
        )
