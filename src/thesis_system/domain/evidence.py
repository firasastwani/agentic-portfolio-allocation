"""Typed research evidence records passed to critic and decision agents."""

from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from thesis_system.domain.market import _require_aware

SourceTier = Literal["primary", "reputable_secondary", "analyst", "social"]
EvidenceKind = Literal["fact", "inference"]
EvidenceDirection = Literal["supports", "contradicts", "context"]
EvidenceCollectionAgent = Literal["research", "macro"]
EvidenceCollectionStatus = Literal["blocked", "complete"]


class FilingCitation(BaseModel):
    hash_scope: Literal["document", "numeric_extract"] = Field(
        default="document", exclude_if=lambda v: v == "document"
    )
    accession: str = Field(pattern=r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")
    locator: str = Field(min_length=1)
    period: date
    quoted_text: str = Field(min_length=1)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    accepted_at: AwareDatetime
    origin: Literal["synthetic", "recorded"]


class ResearchEvidence(BaseModel):
    """One traceable item of research; it is not itself a claim conclusion."""

    id: str = Field(min_length=1)
    claim_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    source_reference: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    published_at: date | None = None
    retrieved_at: datetime
    source_tier: SourceTier
    kind: EvidenceKind
    direction: EvidenceDirection
    limitations: list[str] = Field(default_factory=list)
    filing_citation: FilingCitation | None = None

    @model_validator(mode="after")
    def _retrieval_time_is_aware(self) -> "ResearchEvidence":
        _require_aware(self.retrieved_at, "retrieved_at")
        return self


class EvidenceCollectionResult(BaseModel):
    """Durable result for a bounded read-only evidence collection attempt."""

    id: str = Field(min_length=1)
    agent: EvidenceCollectionAgent
    thesis_id: str = Field(min_length=1)
    status: EvidenceCollectionStatus
    blocking_reason: str | None = None
    claim_evidence_ids: dict[str, list[str]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    evidence_ids: list[str] = Field(default_factory=list)
    explanation: str = Field(max_length=2_000)
