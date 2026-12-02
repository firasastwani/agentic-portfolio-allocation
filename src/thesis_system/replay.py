"""Recorded provider responses for running the real graph without network or model access."""

from dataclasses import replace
from pathlib import Path

from langgraph.runtime import Runtime
from pydantic import AwareDatetime, BaseModel, Field, ValidationError, field_validator

from thesis_system.agents.filings import FrozenFiling
from thesis_system.agents.public_sources import PublicSources
from thesis_system.agents.thesis_parser import ThesisParse
from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.evidence import EvidenceCollectionAgent, ResearchEvidence
from thesis_system.domain.ladder import ReplayPriceReference
from thesis_system.domain.macro import MacroProfile
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.quant import QuantResult, ShareComparison
from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.market_data.pipeline import MarketDataPipeline
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.market_data.snapshots import SnapshotArchive
from thesis_system.market_data.validation import MarketDataValidator


class RecordedEvidence(BaseModel):
    agent: EvidenceCollectionAgent
    claim_index: int = Field(ge=0)
    item: ResearchEvidence


class ReplayCase(BaseModel):
    macro_profile: MacroProfile | None = None
    price_reference: ReplayPriceReference | None = None
    provenance_note: str | None = Field(
        default=None, max_length=1200, exclude_if=lambda v: v is None
    )
    raw_thesis: str
    parsed: ThesisParse
    observed_at: AwareDatetime
    snapshot: MarketSnapshot
    portfolio: PortfolioContext
    evidence: list[RecordedEvidence]
    frozen_filings: list[FrozenFiling] | None = Field(default=None, max_length=32)
    recorded_comparison: ShareComparison | None = None

    @field_validator("price_reference", mode="before")
    @classmethod
    def _usable_reference(cls, value: object) -> ReplayPriceReference | None:
        try:
            return ReplayPriceReference.model_validate(value) if value is not None else None
        except ValidationError:
            return None

    def replay_quant(self, state: RunState, runtime: Runtime[RunContext]) -> RunState:
        if self.recorded_comparison is None or runtime.context.quant_sandbox is not None:
            raise ValueError("A recorded comparison requires an isolated replay context")
        result = QuantResult(
            id=new_id("quant"),
            thesis_id=state["thesis_id"],
            snapshot_id=state["market_snapshot_id"],
            status="complete",
            outputs={"share_comparison": self.recorded_comparison.model_dump()},
            explanation="Synthetic recorded comparison; replay only.",
        )
        runtime.context.store.put_record("quant_result", result.id, result)
        runtime.context.store.audit("fixture_comparison_replayed", {"result_id": result.id})
        return {"quant_result_ids": [result.id]}


class ReplayProviders:
    model_name = "fixture-parser"

    def __init__(self, case: ReplayCase, archive: SnapshotArchive) -> None:
        self.case = case
        self.archive = archive

    def parse(self, raw_thesis: str) -> ThesisParse:
        if raw_thesis != self.case.raw_thesis:
            return ThesisParse(
                direction="neutral",
                horizon="unknown",
                clarification_questions=["Use the recorded thesis for this replay."],
            )
        return self.case.parsed

    def fetch_full_option_chain(self, ticker: str) -> MarketSnapshot:
        if ticker != self.case.snapshot.ticker:
            raise ValueError("Replay ticker mismatch")
        snapshot = self.case.snapshot.model_copy(update={"id": new_id("snapshot")})
        self.archive.save(snapshot)
        return snapshot

    def portfolio(self, ticker: str) -> PortfolioContext:
        if ticker != self.case.portfolio.ticker:
            raise ValueError("Replay portfolio mismatch")
        return self.case.portfolio

    def macro_profile(self, thesis: Thesis) -> MacroProfile:
        if self.case.macro_profile is None:
            raise ValueError("Macro observations unavailable.")
        return self.case.macro_profile

    def collect(self, agent: EvidenceCollectionAgent, thesis: Thesis) -> list[ResearchEvidence]:
        if self.case.frozen_filings is not None:
            source = PublicSources(
                frozen_filings=self.case.frozen_filings, clock=lambda: self.case.observed_at
            )
            return source(agent, thesis)
        return [
            row.item.model_copy(update={"claim_id": thesis.claims[row.claim_index].id})
            for row in self.case.evidence
            if row.agent == agent
        ]


def replay_context(
    context: RunContext, case: ReplayCase, workspace: Path, validation: MarketDataValidationConfig
) -> RunContext:
    archive = SnapshotArchive(workspace)
    providers = ReplayProviders(case, archive)
    pipeline = MarketDataPipeline(
        providers,
        MarketDataValidator(validation),
        archive,
        UsEquityMarketCalendar(),
        clock=lambda: case.observed_at,
    )
    return replace(
        context,
        review_clock=lambda: case.observed_at,
        replay_provenance=case.provenance_note,
        replay_price_reference=case.price_reference,
        thesis_parser=providers,
        market_data=pipeline,
        portfolio_source=providers.portfolio,
        macro_source=providers.macro_profile if case.macro_profile else None,
        evidence_source=providers.collect,
        quant_author=None,
        quant_sandbox=None,
    )
