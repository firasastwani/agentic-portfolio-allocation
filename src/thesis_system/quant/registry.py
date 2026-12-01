"""Tool registry: `quant_tools/INDEX.md`, generated from saved tools' docstrings (plan 7.4)."""

from typing import Literal

from pydantic import BaseModel

ReviewStatus = Literal["unreviewed", "reviewed", "demoted"]


class ToolEntry(BaseModel):
    id: str
    version: int
    content_hash: str
    quantity: str  # e.g. "european_option_price", "implied_vol"
    inputs: list[str]
    outputs: list[str]
    assumptions: list[str]
    status: ReviewStatus
    canonical: bool
    description: str


def search(query: str) -> list[ToolEntry]:
    """Find saved tools by name, description, or input/output signature."""
    raise NotImplementedError("phase 0/2")


def rebuild_index() -> None:
    """Regenerate INDEX.md from the docstrings in `quant_tools/library/`."""
    raise NotImplementedError("phase 0/2")
