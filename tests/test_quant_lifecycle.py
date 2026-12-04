"""Docker integration with a simulated author and a nonfinancial identity contract."""

import json
import os
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from shutil import copyfile

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.conftest import REPO_ROOT
from thesis_system.agents.decision import _verified_break_even
from thesis_system.config import RiskConfig, load_app_config
from thesis_system.domain.quant import QuantResult
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.quant.authoring import AuthoredArtifacts
from thesis_system.quant.construction import ConstructionContext, ConstructionRequest
from thesis_system.quant.registry import entries
from thesis_system.quant.runtime import run_saved_tool
from thesis_system.quant.workflow import build_tool
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store

SOURCE = '''"""[tool]
id = "fixture_echo"
version = 1
tier = "general"
quantity = "fixture_echo"
inputs = ["label"]
outputs = ["label"]
assumptions = []
dependencies = []
foundation_status = "not_applicable"
scope = "synthetic lifecycle test"
domain_behavior = "preserve fixture labels"
boundary_behavior = "missing label raises KeyError"
known_limits = ["nonfinancial test fixture"]
status = "unreviewed"
canonical = true
description = "Echo fixture labels for integration verification"
"""
def run(payload):
    return {"label": payload["label"]}
'''

# A deliberately optimistic recorded suite isolates the independent host check in this fixture.
SUITE = """import json
print(json.dumps({"summary": "simulated author suite", "checks": {
    "reference_cases": True, "property_tests": True, "external_cross_check": True,
    "canonical_agreement": True, "mutation_and_coverage": True}}))
"""


@pytest.mark.skipif(os.getenv("THESIS_TEST_DOCKER") != "1", reason="requires cached Docker image")
def test_real_docker_gate_rejects_fault_then_promotes_and_reuses(tmp_path: Path) -> None:
    sandbox = load_app_config(REPO_ROOT / "config/app.toml").quant.sandbox
    store = Store(tmp_path / "state.db")
    root = tmp_path / "quant_tools"
    refs = root / "reference_cases"
    refs.mkdir(parents=True)
    reference = {"cases": [{"payload": {"label": "control"}, "expected": {"label": "control"}}]}
    (refs / "fixture_echo.json").write_text(json.dumps(reference))
    (root / "holdouts").mkdir()
    (root / "holdouts/fixture_echo.json").write_text(
        '{"cases":[{"payload":{"label":"private"},"expected":{"label":"private"}}]}'
    )
    req = ConstructionRequest(query="fixture echo", tool_id="fixture_echo", tier="general")
    attempts = []

    def author(context: ConstructionContext, references: str) -> AuthoredArtifacts:
        assert context.request == req and json.loads(references) == reference
        attempts.append(context.mode)
        source = SOURCE if len(attempts) > 1 else SOURCE.replace('payload["label"]', '"control"')
        return AuthoredArtifacts(
            candidate_source=source,
            gate_suite_source=SUITE,
            reference_cases_json=json.dumps(reference),
        )

    with pytest.raises(ValueError, match="gate failed"):
        build_tool(req, author, sandbox, store, root=root)
    assert entries(root / "library") == []
    saved = build_tool(req, author, sandbox, store, root=root)
    assert store.promotion_evidence(saved.id, saved.version, saved.content_hash)
    assert store.promotion_evidence(saved.id, saved.version + 1, saved.content_hash) is None
    assert store.promotion_evidence(saved.id, saved.version, "different-content") is None
    assert build_tool(req, author, sandbox, store, root=root) == saved
    assert len(attempts) == 2
    assert run_saved_tool(saved, {"label": "unseen"}, sandbox, library_root=root / "library") == {
        "label": "unseen"
    }


@pytest.mark.skipif(os.getenv("THESIS_TEST_DOCKER") != "1", reason="requires cached Docker image")
def test_option_graph_uses_promoted_fixture_only(tmp_path: Path, risk: RiskConfig) -> None:
    cfg = load_app_config(REPO_ROOT / "config/app.toml")
    fixtures = REPO_ROOT / "tests/fixtures/replay"
    market = ReplayCase.model_validate_json((fixtures / "option_market.json").read_bytes())
    expected = json.loads((fixtures / "option_recorded_output.json").read_text())
    root = tmp_path / "tools"
    refs = root / "reference_cases"
    refs.mkdir(parents=True)
    (refs / "instrument_comparison.json").write_text(
        json.dumps({"cases": [{"payload": {"fixture": "option"}, "expected": expected}]})
    )
    (root / "holdouts").mkdir()
    (root / "holdouts/instrument_comparison.json").write_text(
        json.dumps({"cases": [{"payload": {"fixture": "option-replay"}, "expected": expected}]})
    )
    req = ConstructionRequest(
        query="instrument comparison", tool_id="instrument_comparison", tier="general"
    )

    def recorded_author(context: ConstructionContext, references: str) -> AuthoredArtifacts:
        source = SOURCE.replace("fixture_echo", "instrument_comparison")
        source = source.replace('{"label": payload["label"]}', repr(expected))
        return AuthoredArtifacts(
            candidate_source=source, gate_suite_source=SUITE, reference_cases_json=references
        )

    store = Store(tmp_path / "state.db")
    saved = build_tool(req, recorded_author, cfg.quant.sandbox, store, root=root)
    for scenario in (
        "no_checker",
        "supported",
        "delayed",
        "expired",
        "zero_oi",
        "no_multiplier",
        "no_receipt",
    ):
        case = market.model_copy(deep=True)
        if scenario == "supported":
            for folder in ("reference_cases", "holdouts"):
                (root / folder).mkdir(exist_ok=True)
                relative = Path(folder) / "payoff_break_even.json"
                copyfile(REPO_ROOT / "quant_tools" / relative, root / relative)

            def checker(context: ConstructionContext, references: str) -> AuthoredArtifacts:
                source = SOURCE.replace("fixture_echo", "payoff_break_even")
                source = source.replace(
                    'return {"label": payload["label"]}',
                    'cost = payload["limit_price"] + payload["fees"] / '
                    '(payload["quantity"] * payload["multiplier"])\n'
                    '    sign = 1 if payload["right"] == "call" else -1\n'
                    '    return {"break_even": payload["strike"] + sign * cost, '
                    '"maximum_debit": cost * payload["quantity"] * payload["multiplier"]}',
                )
                return AuthoredArtifacts(
                    candidate_source=source,
                    gate_suite_source=SUITE,
                    reference_cases_json=references,
                )

            build_tool(
                ConstructionRequest(
                    query="payoff break even", tool_id="payoff_break_even", tier="general"
                ),
                checker,
                cfg.quant.sandbox,
                store,
                root=root,
            )
        if scenario == "zero_oi":
            case.snapshot.option_chain[0].open_interest = 0
        if scenario == "no_multiplier":
            case.snapshot.option_chain[0].multiplier = None
        active_store = Store(tmp_path / "separate.db") if scenario == "no_receipt" else store
        ctx = replay_context(
            RunContext(store=active_store, risk=risk), case, tmp_path, cfg.market_data.validation
        )
        ctx = replace(ctx, quant_library=root / "library", quant_sandbox=cfg.quant.sandbox)
        graph = build_graph(InMemorySaver(), review_claims=True)
        run: RunnableConfig = {"configurable": {"thread_id": scenario}}
        graph.invoke({"raw_thesis": case.raw_thesis}, run, context=ctx)
        result = graph.invoke(Command(resume="confirm"), run, context=ctx)
        ticket = active_store.get_ticket(result["ticket_id"])
        assert ticket is not None
        if scenario in {"supported", "delayed", "expired"}:
            assert (ticket.structure, ticket.quantity, ticket.max_loss) == ("long_call", 1, 211)
            assert ticket.decision.option_comparison and ticket.decision.outcome == "proceed"
            if scenario == "supported":
                wrong = ticket.decision.option_comparison.model_copy(update={"break_even": 102.10})
                assert not _verified_break_even(wrong, 1, ctx, ticket.quant_result_ids[0])
            quant = active_store.get_record("quant_result", ticket.quant_result_ids[0], QuantResult)
            assert quant.gate_evidence_hashes[saved.id] == store.promotion_evidence(
                saved.id, saved.version, saved.content_hash
            )
        else:
            assert ticket.structure is None and ticket.decision.outcome == "wait"
        if scenario in {"delayed", "expired"}:
            delay = timedelta(minutes=5) if scenario == "delayed" else timedelta(days=60)

            def delayed_clock(offset: timedelta = delay) -> datetime:
                return market.observed_at + offset

            ctx = replace(ctx, review_clock=delayed_clock)
            resumed = graph.invoke(Command(resume="approve"), run, context=ctx)
            assert resumed["approval"] == "rejected" and "placed" not in resumed
            assert active_store.latest_review(ticket.id) == "rejected"
        else:
            assert (
                graph.invoke(Command(resume="approve"), run, context=ctx)["placed"] == "not_placed"
            )
