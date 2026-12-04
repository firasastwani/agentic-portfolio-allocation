"""Verified execution of saved quant tools through the Docker sandbox only."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from thesis_system.config import QuantSandboxConfig
from thesis_system.quant.registry import LIBRARY_ROOT, ToolEntry, _source_path, entries
from thesis_system.quant.sandbox import SandboxLimits, run_in_sandbox
from thesis_system.quant.versions import retain_version
from thesis_system.storage import Store

RUNNER_PATH = Path(__file__).with_name("tool_runner.py")


def payload_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, allow_nan=False).encode()


def approved_sources(
    ids: list[str], pins: dict[str, str], library: Path, store: Store | None
) -> dict[str, bytes]:
    if len(ids) > 3 or len(set(ids)) != len(ids) or set(ids) != set(pins):
        raise ValueError("Dependencies must have unique, exact hash pins")
    if not ids:
        return {}
    registry = {e.id: e for e in entries(library)}
    sources = {}
    for name in ids:
        entry = registry.get(name)
        if (
            not entry
            or entry.status == "demoted"
            or entry.dependencies
            or entry.tier != "general"
            or not entry.canonical
            or entry.content_hash != pins[name]
            or not store
            or not store.promotion_evidence(name, entry.version, entry.content_hash)
        ):
            raise ValueError(f"Dependency unavailable or unapproved: {name}")
        data = _source_path(entry, library).read_bytes()
        if hashlib.sha256(data).hexdigest() != pins[name]:
            raise ValueError("Dependency source hash changed")
        retain_version(library, pins[name], data)
        sources[name] = data
    return sources


def run_saved_tool(
    entry: ToolEntry,
    payload: dict[str, Any],
    sandbox: QuantSandboxConfig,
    *,
    library_root: Path = LIBRARY_ROOT,
    store: Store | None = None,
) -> dict[str, Any]:
    """Run a registry-listed tool after content-hash verification; never import it on the host."""
    if entry.status == "demoted":
        raise ValueError(f"Demoted tool {entry.id!r} cannot execute")
    if not sandbox.image:
        raise ValueError("Quant sandbox image is not configured")
    source = _source_path(entry, library_root)
    actual_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if actual_hash != entry.content_hash:
        raise ValueError(f"Tool {entry.id!r} no longer matches its registered content hash")
    source = retain_version(library_root, entry.content_hash, source.read_bytes())
    with TemporaryDirectory(prefix="thesis-quant-input-") as directory:
        input_path = Path(directory) / "payload.json"
        input_path.write_bytes(payload_bytes(payload))
        return run_in_sandbox(
            RUNNER_PATH,
            [source, input_path],
            SandboxLimits(sandbox.cpus, sandbox.memory_mb, sandbox.wall_time_s),
            image=sandbox.image,
            dependencies=approved_sources(
                entry.dependencies, entry.dependency_hashes, library_root, store
            ),
        )
