import operator
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, TypedDict

from thesis_system.agents.thesis_parser import ThesisParser
from thesis_system.config import QuantSandboxConfig, RiskConfig
from thesis_system.domain.evidence import EvidenceCollectionAgent, ResearchEvidence
from thesis_system.domain.ladder import ReplayPriceReference
from thesis_system.domain.macro import MacroProfile
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.thesis import IntakeMode, Thesis
from thesis_system.market_data.pipeline import MarketDataPipeline
from thesis_system.quant.registry import LIBRARY_ROOT
from thesis_system.quant.workflow import Author
from thesis_system.storage import Store


class RunState(TypedDict, total=False):
    """Graph state holds IDs only; full records live in the store (plan section 3.4)."""

    intake_mode: IntakeMode
    answered_keys: list[str]
    dialogue: list[tuple[str, str]]
    raw_thesis: str
    thesis_id: str
    preflight_reason: str
    portfolio_status: Literal["available", "overlap", "unavailable", "stale"]
    assessment_status: Literal["complete", "unavailable"]
    closed_session: bool
    settled_analysis: bool
    claims_confirmed: bool
    market_snapshot_id: str
    research_result_id: str
    macro_profile_id: str
    macro_result_id: str
    portfolio_snapshot_id: str
    evidence_ids: Annotated[list[str], operator.add]
    quant_result_ids: list[str]
    objection_ids: list[str]
    decision_id: str
    ticket_id: str
    approval: Literal["approved", "rejected"]
    placed: Literal["execution_agent", "not_placed"]


@dataclass(frozen=True)
class RunContext:
    store: Store
    risk: RiskConfig
    market_data: MarketDataPipeline | None = None
    thesis_parser: ThesisParser | None = None
    quant_sandbox: QuantSandboxConfig | None = None
    quant_library: Path = LIBRARY_ROOT
    quant_author: Author | None = None
    journal_dir: Path | None = None
    replay_provenance: str | None = None
    portfolio_source: Callable[[str], PortfolioContext] | None = None
    evidence_source: (
        Callable[[EvidenceCollectionAgent, Thesis], Sequence[ResearchEvidence]] | None
    ) = None
    macro_source: Callable[[Thesis], MacroProfile] | None = None
    review_clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    replay_price_reference: ReplayPriceReference | None = None
