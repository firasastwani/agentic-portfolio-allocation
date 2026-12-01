import hashlib
from pathlib import Path

import pytest

from thesis_system.quant.gate import CHECKS, GateResult
from thesis_system.quant.promotion import promote_candidate
from thesis_system.quant.registry import entries
from thesis_system.storage import Store


def _gate(path: Path, *, ok: bool = True) -> GateResult:
    return GateResult(
        tool_path=str(path),
        passed={check: ok for check in CHECKS},
        log="passed" if ok else "failed",
        evidence_hash="evidence",
        candidate_hash=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _candidate(path: Path, *, version: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'''"""[tool]
id = "example_price"
version = {version}
tier = "general"
quantity = "example_price"
inputs = ["spot"]
outputs = ["value"]
assumptions = []
dependencies = []
foundation_status = "not_applicable"
scope = "example"
domain_behavior = "positive spot"
boundary_behavior = "reject non-positive spot"
known_limits = []
status = "unreviewed"
canonical = true
description = "example tool"
"""
'''
    )


def test_promote_requires_gate_and_persists_index_and_audit(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    candidate = scratch / "general" / "example_price.py"
    _candidate(candidate)
    library = tmp_path / "library"
    index = tmp_path / "INDEX.md"
    store = Store(tmp_path / "state.db")

    with pytest.raises(ValueError, match="every gate"):
        promote_candidate(
            candidate, _gate(candidate, ok=False), scratch_root=scratch, library_root=library
        )

    promoted = promote_candidate(
        candidate,
        _gate(candidate),
        scratch_root=scratch,
        library_root=library,
        index_path=index,
        store=store,
    )

    assert promoted.id == "example_price"
    assert [entry.id for entry in entries(library)] == ["example_price"]
    assert "example_price" in index.read_text()
    assert candidate.exists()


def test_promote_replacement_requires_higher_version_and_audits(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    candidate = scratch / "general" / "example_price.py"
    library = tmp_path / "library"
    index = tmp_path / "INDEX.md"
    store = Store(tmp_path / "state.db")
    _candidate(candidate, version=1)
    promote_candidate(
        candidate,
        _gate(candidate),
        scratch_root=scratch,
        library_root=library,
        index_path=index,
        store=store,
    )
    _candidate(candidate, version=2)
    promoted = promote_candidate(
        candidate,
        _gate(candidate),
        scratch_root=scratch,
        library_root=library,
        index_path=index,
        store=store,
    )

    assert promoted.version == 2
    with store._connect() as conn:
        events = [row[0] for row in conn.execute("SELECT kind FROM audit_event ORDER BY id")]
    assert events == ["tool_promoted", "tool_promoted", "canonical_tool_replaced"]
