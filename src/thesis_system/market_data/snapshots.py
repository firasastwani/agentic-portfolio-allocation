"""Immutable on-disk archive for live quotes and option chains used by a recommendation."""

import os
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from thesis_system.domain.market import MarketSnapshot
from thesis_system.market_data.validation import MarketDataValidationReport


class ValidationArchiveRecord(BaseModel):
    """Immutable context for the quality decision made on one archived snapshot."""

    snapshot_id: str
    validated_at: datetime
    purpose: Literal["analysis", "pricing"]
    market_is_open: bool
    report: MarketDataValidationReport


class SnapshotArchive:
    def __init__(self, workspace: Path) -> None:
        self._root = workspace / "snapshots" / "market"
        self._root.mkdir(parents=True, exist_ok=True)

    def save(self, snapshot: MarketSnapshot) -> Path:
        """Write once; an existing snapshot ID must have identical content."""
        path = self._root / f"{snapshot.id}.json"
        body = snapshot.model_dump_json(indent=2)
        if path.exists():
            if path.read_text() != body:
                raise ValueError(
                    f"snapshot id {snapshot.id!r} already exists with different content"
                )
            return path
        temporary = path.with_suffix(".tmp")
        temporary.write_text(body)
        os.replace(temporary, path)
        return path

    def save_validation(self, record: ValidationArchiveRecord) -> Path:
        """Write the validation decision once, retaining rejected-contract reasons."""
        path = self._root / f"{record.snapshot_id}.validation.json"
        body = record.model_dump_json(indent=2)
        if path.exists():
            if path.read_text() != body:
                raise ValueError(
                    f"validation record for snapshot {record.snapshot_id!r} already differs"
                )
            return path
        temporary = path.with_suffix(".tmp")
        temporary.write_text(body)
        os.replace(temporary, path)
        return path
