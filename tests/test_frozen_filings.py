import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.conftest import REPO_ROOT
from thesis_system.agents.filings import FrozenFiling, filing_evidence
from thesis_system.config import MarketDataValidationConfig, RiskConfig
from thesis_system.domain.evidence import ResearchEvidence
from thesis_system.domain.thesis import Claim, Condition, InsiderAssertion, RevenueAssertion, Thesis
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store

NOW = datetime(2026, 11, 30, 15, tzinfo=UTC)
PERIOD = date(2026, 9, 30)
SENTENCE = "Revenue for the quarter ended 2026-09-30 was USD 75.4 million."
HTML = f"<html><body><p>{SENTENCE}</p></body></html>"
ACCESSION = "0000000001-26-000017"


def document(body: str = HTML, **updates: object) -> FrozenFiling:
    return FrozenFiling.model_validate(
        {
            "origin": "synthetic",
            "ticker": "DEMO",
            "cik": "0000000001",
            "form": "8-K",
            "accession": ACCESSION,
            "filename": "exhibit.htm",
            "document_type": "EX-99.1",
            "accepted_at": NOW - timedelta(days=1),
            "retrieved_at": NOW,
            "body": body,
            "sha256": hashlib.sha256(body.encode()).hexdigest(),
            **updates,
        }
    )


def thesis() -> Thesis:
    claim = Claim(
        id="claim1",
        statement="Reported quarterly revenue was at least USD 80 million.",
        kind="fundamental",
        horizon="quarter ended 2026-09-30",
        filing_assertion=RevenueAssertion.model_validate(
            dict(
                metric="reported_revenue",
                period_end=PERIOD,
                duration="quarter",
                minimum_usd_millions=80,
            )
        ),
        invalidate_if=[
            Condition(description="Reported revenue below USD 80 million", source="EDGAR")
        ],
    )
    return Thesis(
        id="test",
        raw_text=claim.statement,
        tickers=["DEMO"],
        direction="bullish",
        horizon=claim.horizon,
        claims=[claim],
        parser_model="fixture",
        parser_prompt_version="fixture",
    )


@pytest.mark.parametrize(
    "failure",
    [
        "future_acceptance",
        "future_capture",
        "body_missing",
        "index",
        "ambiguous",
        "bad_hash",
        "future_period",
        "wrong_kind",
        "untyped",
        "wrong_ticker",
        "wrong_exhibit",
    ],
)
def test_unusable_filing_never_establishes_claim(failure: str) -> None:
    idea = thesis()
    f = document()
    if failure == "future_acceptance":
        f.accepted_at = NOW + timedelta(hours=1)
    elif failure == "future_capture":
        f.retrieved_at = NOW + timedelta(seconds=1)
    elif failure == "body_missing":
        f.body = None
    elif failure == "index":
        f = document("<html><body><a>EX-99.1</a></body></html>")
    elif failure == "ambiguous":
        f = document(HTML.replace("</p>", f"</p><p>{SENTENCE}</p>"))
    elif failure == "bad_hash":
        f.sha256 = "0" * 64
    elif failure == "future_period":
        f.accepted_at = datetime(2026, 9, 1, tzinfo=UTC)
    elif failure == "wrong_kind":
        idea.claims[0].kind = "valuation"
    elif failure == "untyped":
        idea.claims[0].filing_assertion = None
    elif failure == "wrong_ticker":
        f.ticker = "OTHER"
    else:
        f.document_type = "8-K"
    assert not filing_evidence([f], idea, NOW)


@pytest.mark.parametrize(("form", "duration"), [("10-Q", "quarter"), ("10-K", "year")])
def test_segment_table_requires_exact_context(
    form: str, duration: Literal["quarter", "year"]
) -> None:
    body = (
        f"<html><body><table><caption>Segment revenue (USD millions)</caption>"
        f"<tr><th>Segment</th><th>{duration.title()} ended {PERIOD}</th></tr>"
        "<tr><td>Cloud</td><td>94.5</td></tr></table></body></html>"
    )
    f = document(body, form=form, document_type=form)
    idea = thesis()
    assertion = idea.claims[0].filing_assertion
    assert isinstance(assertion, RevenueAssertion)
    assertion.duration = duration
    assertion.segment = "Cloud"
    (row,) = filing_evidence([f], idea, NOW)
    cite = row.filing_citation
    assert row.direction == "supports" and cite
    assert (cite.period, cite.quoted_text, cite.locator) == (
        PERIOD,
        "94.5",
        "/html/body/table[1]/tr[2]/td[2]",
    )
    assertion.segment = "Retail"
    assert not filing_evidence([f], idea, NOW)


@pytest.mark.parametrize(
    ("code", "side", "expected"),
    [("P", "A", "purchase"), ("S", "D", "sale"), ("A", "A", None), ("P", "D", None)],
)
def test_form_four_filters_grants_sides_duplicates_and_amendments(
    code: str, side: str, expected: str | None
) -> None:
    body = f"""<ownershipDocument><documentType>4</documentType><issuer>
    <issuerTradingSymbol>DEMO</issuerTradingSymbol><issuerCik>0000000001</issuerCik></issuer>
    <reportingOwner><reportingOwnerId><rptOwnerCik>0000000002</rptOwnerCik></reportingOwnerId>
    </reportingOwner><nonDerivativeTable><nonDerivativeTransaction>
    <transactionDate><value>{PERIOD}</value></transactionDate><transactionCoding>
    <transactionCode>{code}</transactionCode></transactionCoding><transactionAmounts>
    <transactionShares><value>100</value></transactionShares><transactionAcquiredDisposedCode>
    <value>{side}</value></transactionAcquiredDisposedCode></transactionAmounts>
    </nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""
    f = document(body, form="4", document_type="4", filename="ownership.xml")
    idea = thesis()
    claim = idea.claims[0]
    claim.kind = "flow"
    for action in ("purchase", "sale"):
        claim.filing_assertion = InsiderAssertion.model_validate(
            {
                "metric": "reported_insider_trade",
                "transaction_date": PERIOD,
                "owner_cik": "0000000002",
                "transaction": action,
            }
        )
        rows = filing_evidence([f, f], idea, NOW)
        if expected == action:
            (row,) = rows
            assert row.direction == "supports" and row.filing_citation
            assert row.filing_citation.quoted_text == code
            assert row.filing_citation.locator.endswith(
                "Transaction[1]/transactionCoding/transactionCode"
            )
        else:
            assert not rows
        amendment = f.model_copy(update={"form": "4/A", "accession": "0000000001-26-000018"})
        assert not filing_evidence([f, amendment, amendment], idea, NOW)


def test_frozen_exhibit_reaches_graph_critic(
    tmp_path: Path, store: Store, risk: RiskConfig
) -> None:
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/frozen_earnings.json").read_bytes()
    )
    graph = build_graph(InMemorySaver(), review_claims=True, replay=case)
    run: RunnableConfig = {"configurable": {"thread_id": "filing-test"}}
    ctx = replay_context(
        RunContext(store=store, risk=risk), case, tmp_path, MarketDataValidationConfig()
    )
    graph.invoke({"raw_thesis": case.raw_thesis}, run, context=ctx)
    result = graph.invoke(Command(resume="confirm"), run, context=ctx)
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket and ticket.decision.outcome == "wait"
    (objection,) = [o for o in ticket.decision.objections if o.severity == "material"]
    (eid,) = objection.evidence_ids
    item = store.get_record("evidence", eid, ResearchEvidence)
    (claim,) = store.get_record("thesis", ticket.thesis_id, Thesis).claims
    assert item.claim_id == objection.target == claim.id
    assert item.source_reference.startswith("fixture:edgar/") and item.filing_citation
    assert (
        item.filing_citation.accession,
        item.filing_citation.quoted_text,
        item.filing_citation.locator,
    ) == (ACCESSION, SENTENCE, "/html/body/p[1]")
