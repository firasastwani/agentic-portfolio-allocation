"""Host-owned promotion of a gated scratch tool into the reusable quant library."""

import hashlib
import os
import shutil
from pathlib import Path

from thesis_system.quant.gate import GateResult
from thesis_system.quant.registry import (
    INDEX_PATH,
    LIBRARY_ROOT,
    ToolEntry,
    _source_path,
    entries,
    rebuild_index,
)
from thesis_system.quant.versions import retain_version
from thesis_system.storage import Store

SCRATCH_ROOT = LIBRARY_ROOT.parent / "scratch"


def _within(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as error:
        raise ValueError(f"Candidate must be inside scratch root: {root}") from error
    return resolved


def _candidate_entry(candidate: Path, scratch_root: Path) -> ToolEntry:
    """Read candidate metadata by temporarily placing no executable code in the library."""
    from thesis_system.quant.registry import _entry_from_module

    tier = candidate.parent.name
    if tier not in {"general", "specialized"}:
        raise ValueError("Scratch candidate must be in a general or specialized subdirectory")
    # The registry parser only reads source; a scratch-local root keeps promotion validation
    # independent of imports or execution.
    scratch_library = scratch_root.parent / "scratch_library_view"
    target = scratch_library / tier / candidate.name
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(candidate, target)
        return _entry_from_module(tier, target, scratch_library)  # type: ignore[arg-type]
    finally:
        if target.exists():
            target.unlink()
        if target.parent.exists() and not any(target.parent.iterdir()):
            target.parent.rmdir()
        if scratch_library.exists() and not any(scratch_library.iterdir()):
            scratch_library.rmdir()


def promote_candidate(
    candidate_path: Path,
    gate: GateResult,
    *,
    scratch_root: Path = SCRATCH_ROOT,
    library_root: Path = LIBRARY_ROOT,
    index_path: Path = INDEX_PATH,
    store: Store | None = None,
) -> ToolEntry:
    """Atomically promote a scratch candidate only after a complete passing gate.

    A replacement keeps its stable tool id, increases its version, and may replace the canonical
    implementation only when the gate's canonical-agreement check passed. The scratch source is
    intentionally retained for postmortem/reproducibility; callers may archive it separately.
    """
    candidate = _within(candidate_path, scratch_root)
    if not candidate.is_file():
        raise ValueError("Candidate must be an existing Python file")
    if not gate.ok:
        raise ValueError("A tool cannot be promoted until every gate check passes")
    if Path(gate.tool_path).resolve() != candidate:
        raise ValueError("Gate result is not bound to this exact scratch candidate")

    candidate_entry = _candidate_entry(candidate, scratch_root)
    if candidate_entry.content_hash != gate.candidate_hash:
        raise ValueError("Candidate contents differ from the passing gate")
    if candidate_entry.status != "unreviewed":
        raise ValueError("Newly promoted tools must be marked unreviewed")
    current = {entry.id: entry for entry in entries(library_root)}
    prior = current.get(candidate_entry.id)
    destination = library_root / candidate_entry.tier / candidate.name
    if prior is not None:
        if prior.tier != candidate_entry.tier or candidate_entry.version <= prior.version:
            raise ValueError("A replacement must retain tier and increase its version")
        if candidate_entry.canonical and not gate.passed["canonical_agreement"]:
            raise ValueError("Canonical replacement requires canonical agreement")
        destination = _source_path(prior, library_root)
        if candidate.name != destination.name:
            raise ValueError("A replacement must retain its existing module filename")
    elif any(
        entry.quantity == candidate_entry.quantity and entry.canonical for entry in current.values()
    ):
        if candidate_entry.canonical:
            raise ValueError(
                "A quantity already has a canonical tool; use its stable id to replace it"
            )
    elif not candidate_entry.canonical:
        raise ValueError("The first saved tool for a quantity must be canonical")
    else:
        destination = library_root / candidate_entry.tier / candidate.name

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".promoting")
    previous_source = destination.read_bytes() if destination.exists() else None
    try:
        shutil.copyfile(candidate, temporary)
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != gate.candidate_hash:
            raise ValueError("Candidate changed during promotion")
        if prior is not None and previous_source is not None:
            retain_version(library_root, prior.content_hash, previous_source)
        retain_version(library_root, gate.candidate_hash, temporary.read_bytes())
        os.replace(temporary, destination)
        rebuild_index(library_root=library_root, index_path=index_path)
        promoted = next(entry for entry in entries(library_root) if entry.id == candidate_entry.id)
    except Exception:
        temporary.unlink(missing_ok=True)
        if previous_source is None:
            destination.unlink(missing_ok=True)
        else:
            destination.write_bytes(previous_source)
        raise
    if store is not None:
        payload = {
            "tool_id": promoted.id,
            "version": promoted.version,
            "content_hash": promoted.content_hash,
            "tier": promoted.tier,
            "gate_evidence_hash": gate.evidence_hash,
            "verified_verticals": gate.verified_verticals,
        }
        store.audit("tool_promoted", payload)
        if prior is not None and promoted.canonical:
            store.audit(
                "canonical_tool_replaced", {**payload, "prior_content_hash": prior.content_hash}
            )
    return promoted
