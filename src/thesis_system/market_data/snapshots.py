"""Immutable on-disk archive for live quotes and option chains used by a recommendation."""

import os
from pathlib import Path

from thesis_system.domain.market import MarketSnapshot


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
