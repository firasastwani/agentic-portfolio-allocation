"""Bounded host preparation for agent-authored quant tool construction and repair."""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from thesis_system.quant.promotion import SCRATCH_ROOT
from thesis_system.quant.registry import (
    LIBRARY_ROOT,
    ToolBuildContextPacket,
    build_context_packet,
    entries,
)

_TOOL_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
ToolTier = Literal["general", "specialized"]


class ConstructionRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1_000)
    tool_id: str = Field(min_length=1, max_length=64)
    tier: ToolTier
    dependency_ids: list[str] = Field(default_factory=list, max_length=3)


class ConstructionContext(BaseModel):
    request: ConstructionRequest
    candidate_path: str
    dependencies: ToolBuildContextPacket
    mode: Literal["build", "repair"]
    predecessor: ToolBuildContextPacket | None = None


def prepare_construction(
    request: ConstructionRequest,
    *,
    mode: Literal["build", "repair"] = "build",
    library_root: Path = LIBRARY_ROOT,
    scratch_root: Path = SCRATCH_ROOT,
) -> ConstructionContext:
    """Create the only source-bearing packet allowed for an authoring/repair model turn."""
    if not _TOOL_ID.fullmatch(request.tool_id):
        raise ValueError("Tool id must be a lowercase snake_case identifier")
    available = {entry.id: entry for entry in entries(library_root)}
    missing = set(request.dependency_ids) - set(available)
    if missing:
        raise ValueError(f"Unknown selected dependencies: {sorted(missing)}")
    selected = [available[tool_id] for tool_id in request.dependency_ids]
    packet = build_context_packet(request.query, selected, library_root=library_root)
    candidate = (scratch_root / request.tier / f"{request.tool_id}.py").resolve()
    try:
        candidate.relative_to((scratch_root / request.tier).resolve())
    except ValueError as error:
        raise ValueError("Candidate path escapes scratch root") from error
    return ConstructionContext(
        request=request, candidate_path=str(candidate), dependencies=packet, mode=mode
    )
