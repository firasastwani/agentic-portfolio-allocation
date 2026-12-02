import hashlib
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from thesis_system.domain.ladder import ManualLadder
from thesis_system.domain.quant import (
    ComparisonProvenance,
    LongOptionComparison,
    ShareComparison,
    VerticalComparison,
)

Structure = Literal["shares", "long_call", "long_put", "call_debit_spread", "put_debit_spread"]
Outcome = Literal["proceed", "proceed_modified", "wait", "reject"]

DISCLAIMER = (
    "This system checks execution quality, not whether the thesis is right. "
    "The thesis still has to be right."
)


class Objection(BaseModel):
    id: str
    text: str
    severity: Literal["fatal", "material", "minor"]
    target: str  # claim id or ticket field the objection attacks
    evidence_ids: list[str] = Field(default_factory=list)  # empty means inference
    disposition: Literal["accepted", "rebutted", "unresolved"] | None = None
    rationale: str | None = None
    rebuttal_evidence_ids: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    id: str
    outcome: Outcome
    objections: list[Objection]
    what_would_change_mind: str
    model: str
    prompt_version: str
    share_comparison: ShareComparison | None = Field(default=None, exclude_if=lambda v: v is None)
    vertical_comparison: VerticalComparison | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    option_comparison: LongOptionComparison | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    evidence_ids: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def _complete_objection_ledger(self) -> "Decision":
        for objection in self.objections:
            if (
                self.outcome in {"proceed", "proceed_modified"}
                and objection.severity == "fatal"
                and objection.disposition != "rebutted"
            ):
                raise ValueError("An unrebutted fatal objection requires wait or reject")
            if objection.disposition is None:
                raise ValueError(f"Objection {objection.id!r} has no disposition")
            if not objection.rationale:
                raise ValueError(f"Objection {objection.id!r} needs a disposition rationale")
            if objection.disposition == "rebutted" and not objection.rebuttal_evidence_ids:
                raise ValueError(f"Rebutted objection {objection.id!r} must cite evidence")
        return self


class Ticket(BaseModel):
    id: str
    thesis_id: str
    created_at: datetime
    decision: Decision
    ticker: str | None = None
    structure: Structure | None = None
    quantity: float | None = None
    limit_price: float | None = None
    max_loss: float | None = None
    equity_at_ticket: float | None = None
    invalidation: list[str] = Field(default_factory=list)
    snapshot_id: str | None = None
    quant_result_ids: list[str] = Field(default_factory=list)
    disclaimer: str = DISCLAIMER
    manual_ladder: ManualLadder | None = Field(default=None, exclude_if=lambda value: value is None)
    replay_provenance: str | None = Field(default=None, exclude_if=lambda value: value is None)
    comparison_provenance: ComparisonProvenance | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @property
    def reviewable(self) -> bool:
        return (
            self.decision.outcome in {"proceed", "proceed_modified"}
            and self.structure is not None
            and self.limit_price is not None
            and self.limit_price > 0
        )

    def content_hash(self) -> str:
        """Hash that an approval is bound to; any edit to the ticket invalidates it."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()
