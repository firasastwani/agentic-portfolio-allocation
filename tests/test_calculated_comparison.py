"""Real graph and isolated Docker with synthetic observations and a simulated author."""

import os
import sqlite3
from dataclasses import replace
from pathlib import Path
from shutil import copytree

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.conftest import REPO_ROOT
from tests.test_financial_bootstrap import BODIES
from tests.test_quant_lifecycle import SOURCE, SUITE
from thesis_system.config import RiskConfig, load_app_config
from thesis_system.domain.quant import QuantResult
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.quant.authoring import AuthoredArtifacts
from thesis_system.quant.construction import ConstructionContext, ConstructionRequest
from thesis_system.quant.workflow import build_tool
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store


@pytest.mark.skipif(os.getenv("THESIS_TEST_DOCKER") != "1", reason="requires cached Docker image")
def test_calculated_graph_reuses_promotions_and_binds_archive(
    tmp_path: Path, risk: RiskConfig
) -> None:
    cfg = load_app_config(REPO_ROOT / "config/app.toml")
    store = Store(tmp_path / "main.db")
    root = tmp_path / "tools"
    for folder in ("reference_cases", "holdouts"):
        copytree(REPO_ROOT / "quant_tools" / folder, root / folder)

    def author(ctx: ConstructionContext, refs: str) -> AuthoredArtifacts:
        name = ctx.request.tool_id
        metadata = SOURCE.partition("def run")[0].replace("fixture_echo", name)
        return AuthoredArtifacts(
            candidate_source=metadata + BODIES[name],
            gate_suite_source=SUITE,
            reference_cases_json=refs,
        )

    def unexpected_author(ctx: ConstructionContext, refs: str) -> AuthoredArtifacts:
        raise AssertionError("An already populated library must not invoke an author")

    for name in ("payoff_break_even", "instrument_comparison"):
        saved = build_tool(
            ConstructionRequest(query=name, tool_id=name, tier="general"),
            author,
            cfg.quant.sandbox,
            store,
            root=root,
        )
    for scenario in (
        "calculated",
        "different_budget",
        "illiquid",
        "tampered",
        "altered_output",
        "missing_receipt",
    ):
        case = ReplayCase.model_validate_json(
            (REPO_ROOT / "tests/fixtures/replay/option_market.json").read_bytes()
        )
        assert case.recorded_comparison is None
        case.portfolio.equity = 8800 if scenario == "different_budget" else 6900
        quote = case.snapshot.option_chain[0]
        quote.bid, quote.ask = 2.1, 2.2
        if scenario == "illiquid":
            quote.open_interest = 0
        active = Store(tmp_path / "empty.db") if scenario == "missing_receipt" else store
        ctx = replay_context(
            RunContext(store=active, risk=risk), case, tmp_path, cfg.market_data.validation
        )
        ctx = replace(
            ctx,
            quant_author=unexpected_author,
            quant_library=root / "library",
            quant_sandbox=cfg.quant.sandbox,
            journal_dir=tmp_path / "journal",
        )
        graph = build_graph(InMemorySaver(), review_claims=True)
        config: RunnableConfig = {"configurable": {"thread_id": scenario}}
        graph.invoke({"raw_thesis": case.raw_thesis}, config, context=ctx)
        result = graph.invoke(Command(resume="confirm"), config, context=ctx)
        ticket = active.get_ticket(result["ticket_id"])
        assert ticket and ticket.snapshot_id
        quant = active.get_record("quant_result", ticket.quant_result_ids[0], QuantResult)
        if scenario == "missing_receipt":
            assert ticket.decision.outcome == "wait" and quant.status == "blocked"
            continue
        provenance = ticket.comparison_provenance
        assert provenance and provenance == quant.comparison_provenance
        assert provenance.quote_source == "fixture" and provenance.quote_as_of == case.observed_at
        assert provenance.portfolio_snapshot_id == result["portfolio_snapshot_id"]
        assert provenance.max_loss_usd == (880 if scenario == "different_budget" else 690)
        assert provenance.risk_version == risk.version
        assert (provenance.tool_id, provenance.version, provenance.source_hash) == (
            saved.id,
            saved.version,
            saved.content_hash,
        )
        assert provenance.gate_hash == active.promotion_evidence(
            saved.id, saved.version, saved.content_hash
        )
        journal = (tmp_path / "journal" / f"{ticket.id}.md").read_text()
        assert all(
            value in journal
            for value in (
                ticket.snapshot_id,
                provenance.archive_hash,
                provenance.input_hash,
                provenance.source_hash,
                provenance.gate_hash,
                f"{saved.id} v{saved.version}",
            )
        )
        if scenario == "illiquid":
            assert ticket.structure == "shares" and ticket.quantity == 23
            assert quant.outputs["scenario_pnl_usd"] == {"no_trade": 0, "shares": 230}
        else:
            units = 4 if scenario == "different_budget" else 3
            assert (ticket.structure, ticket.quantity, ticket.max_loss) == (
                "long_call",
                units,
                units * 220,
            )
            assert quant.outputs["scenario_pnl_usd"] == {
                "no_trade": 0,
                "shares": 290 if units == 4 else 230,
                quote.contract_symbol: units * 780,
            }
        if scenario == "tampered":
            path = tmp_path / "snapshots" / "market" / f"{ticket.snapshot_id}.json"
            path.write_text(path.read_text().replace('"bid": 2.1', '"bid": 1.9'))
        if scenario == "altered_output":
            with sqlite3.connect(tmp_path / "main.db") as conn:
                conn.execute(
                    """UPDATE record SET body=json_set(body,'$.outputs.terminal_spot',999)
                       WHERE kind='quant_result' AND id=?""",
                    (quant.id,),
                )
        end = graph.invoke(Command(resume="approve"), config, context=ctx)
        if scenario in {"tampered", "altered_output"}:
            assert end["approval"] == "rejected" and "placed" not in end
        else:
            assert end["approval"] == "approved" and end["placed"] == "not_placed"
