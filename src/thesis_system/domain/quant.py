"""Typed, provenance-bearing output from the host-controlled quant coordinator."""

from typing import Literal

from pydantic import BaseModel, Field


class QuantResult(BaseModel):
    id: str
    thesis_id: str
    snapshot_id: str | None = None
    status: Literal["blocked", "complete"]
    blocking_reason: str | None = None
    searched_tool_ids: list[str] = Field(default_factory=list)
    tool_ids: list[str] = Field(default_factory=list)
    tool_hashes: dict[str, str] = Field(default_factory=dict)
    outputs: dict[str, object] = Field(default_factory=dict)
    explanation: str = Field(max_length=2_000)
