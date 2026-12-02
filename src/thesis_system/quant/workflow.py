"""Host-owned construction and reuse. Authoring input contains no thesis or account data."""

import ast
import fcntl
import json
from collections.abc import Callable
from pathlib import Path

from thesis_system.config import ModelsConfig, QuantSandboxConfig
from thesis_system.models import chat_model
from thesis_system.quant.authoring import AuthoredArtifacts, materialize_artifacts
from thesis_system.quant.construction import (
    ConstructionContext,
    ConstructionRequest,
    prepare_construction,
)
from thesis_system.quant.gate import run_gate
from thesis_system.quant.promotion import promote_candidate
from thesis_system.quant.registry import (
    LIBRARY_ROOT,
    ToolEntry,
    _entry_from_module,
    _source_path,
    build_context_packet,
    entries,
)
from thesis_system.quant.runtime import approved_sources
from thesis_system.quant.sandbox import SandboxLimits
from thesis_system.storage import Store

BOOTSTRAP = (
    "black_scholes_greeks",
    "implied_volatility",
    "realized_volatility",
    "payoff_break_even",
    "instrument_comparison",
    "binomial_tree",
)
Author = Callable[[ConstructionContext, str], AuthoredArtifacts]


def model_author(models: ModelsConfig) -> Author:
    def author(context: ConstructionContext, references: str) -> AuthoredArtifacts:
        model = chat_model("quant", models).with_structured_output(AuthoredArtifacts)
        result = model.invoke(
            [
                (
                    "system",
                    "Author a pure Python quant module with run(payload), a [tool] TOML "
                    "docstring, and an executable standalone gate suite. Only explicitly provided "
                    "dependencies are available. Preserve the requested id, tier and quantity. "
                    "Metadata must include version, inputs, outputs, assumptions, dependencies, "
                    "foundation_status, scope, domain_behavior, boundary_behavior, known_limits, "
                    "status (unreviewed), canonical, description. Test reference_cases, "
                    "property_tests, external_cross_check, canonical_agreement, "
                    "mutation_and_coverage. The suite gets candidate, independent references "
                    "and optional predecessor paths as argv, and must "
                    "import selected dependencies as quantdep_<id> and declare dependency_hashes "
                    "in the tool metadata. A repaired specialization declares uses_general. "
                    "print JSON with checks and summary. Report missing evidence as failure.",
                ),
                (
                    "human",
                    json.dumps(
                        {
                            "request": context.request.model_dump(),
                            "dependencies": context.dependencies.model_dump(),
                            "predecessor": context.predecessor.model_dump()
                            if context.predecessor
                            else None,
                            "mode": context.mode,
                            "reference_cases": json.loads(references),
                        }
                    ),
                ),
            ]
        )
        if not isinstance(result, AuthoredArtifacts):
            raise ValueError("Invalid quant author response")
        return result

    return author


def build_tool(
    request: ConstructionRequest,
    author: Author,
    sandbox: QuantSandboxConfig,
    store: Store,
    *,
    root: Path = LIBRARY_ROOT.parent,
    replace: bool = False,
    predecessor: ToolEntry | None = None,
) -> ToolEntry:
    root.mkdir(exist_ok=True, parents=True)
    with (root / ".build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _build_locked(
            request, author, sandbox, store, root=root, replace=replace, predecessor=predecessor
        )


def _build_locked(
    request: ConstructionRequest,
    author: Author,
    sandbox: QuantSandboxConfig,
    store: Store,
    *,
    root: Path,
    replace: bool,
    predecessor: ToolEntry | None,
) -> ToolEntry:
    library = root / "library"
    context = prepare_construction(
        request,
        mode="repair" if replace else "build",
        library_root=library,
        scratch_root=root / "scratch",
    )
    prior = next((e for e in entries(library) if e.id == request.tool_id), None)
    if predecessor:
        if not store.promotion_evidence(
            predecessor.id, predecessor.version, predecessor.content_hash
        ):
            raise ValueError("Predecessor has no promotion receipt")
        context.predecessor = build_context_packet(
            request.query, [predecessor], library_root=library
        )
    pins = {s.entry.id: s.entry.content_hash for s in context.dependencies.dependencies}
    sources = approved_sources(request.dependency_ids, pins, library, store)
    if prior and not replace:
        if (
            prior.status == "demoted"
            or not prior.canonical
            or prior.tier != request.tier
            or prior.dependency_hashes != pins
            or prior.dependencies != request.dependency_ids
            or not store.promotion_evidence(prior.id, prior.version, prior.content_hash)
        ):
            raise ValueError("Existing tool is ineligible for reuse")
        return prior
    references = root / "reference_cases" / f"{request.tool_id}.json"
    if not references.is_file():
        raise ValueError(f"Independent reference cases required for {request.tool_id}")
    reference_text = references.read_text()
    holdout = root / "holdouts" / references.name
    requires_holdout = request.tool_id in BOOTSTRAP
    if requires_holdout and not holdout.is_file():
        raise ValueError(f"Independent holdouts required for {request.tool_id}")
    if not isinstance(json.loads(reference_text), dict) or not json.loads(reference_text):
        raise ValueError("Independent reference cases must be a nonempty object")
    artifacts = materialize_artifacts(context, author(context, reference_text))
    path = Path(artifacts.candidate_path)
    entry = _entry_from_module(request.tier, path, root / "scratch")
    if (
        entry.id != request.tool_id
        or entry.dependencies != request.dependency_ids
        or entry.dependency_hashes != pins
    ):
        raise ValueError("Authored metadata does not match the requested identity and dependencies")
    if predecessor and replace:
        if (
            prior != predecessor
            or entry.quantity != prior.quantity
            or entry.canonical != prior.canonical
            or entry.foundation_status != "uses_general"
            or entry.version != prior.version + 1
        ):
            raise ValueError("Refactor must preserve identity and advance one version")
        imports = {
            alias.name
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        if not all(f"quantdep_{name}" in imports for name in pins):
            raise ValueError("Refactor must import each approved foundation")
    gate = run_gate(
        path,
        Path(artifacts.suite_path),
        references,
        holdout_path=holdout if requires_holdout or holdout.is_file() else None,
        image=sandbox.image,
        limits=SandboxLimits(sandbox.cpus, sandbox.memory_mb, sandbox.wall_time_s),
        canonical_tool_path=_source_path(prior, library) if prior else None,
        dependencies=sources,
    )
    if not gate.ok:
        store.audit("quant_gate_failed", {"tool_id": entry.id, "checks": gate.passed})
        raise ValueError(f"Quant gate failed for {entry.id}")
    return promote_candidate(
        path,
        gate,
        scratch_root=root / "scratch",
        library_root=library,
        index_path=root / "INDEX.md",
        store=store,
    )


def bootstrap(
    author: Author, sandbox: QuantSandboxConfig, store: Store, *, root: Path = LIBRARY_ROOT.parent
) -> None:
    for tool_id in BOOTSTRAP:
        build_tool(
            ConstructionRequest(query=tool_id, tool_id=tool_id, tier="general"),
            author,
            sandbox,
            store,
            root=root,
        )
